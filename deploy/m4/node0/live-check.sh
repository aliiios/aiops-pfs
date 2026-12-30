#!/usr/bin/env bash
# shellcheck disable=SC2015  # "A && ok || ko" est sur : ok et ko reussissent toujours.
# Verification EN LECTURE SEULE de la chaine de notification M4 sur node0 (guide operateur, section 4.2).
# Ne modifie rien : aucun service arrete, aucune ecriture en base, aucun secret affiche.
#
#   services M4 -> API (/ready, /metrics) -> Prometheus (cible, 3 regles, Alertmanager declare)
#   -> Alertmanager -> pour CHAQUE incident actif : serie /metrics, alerte Prometheus, alerte
#   Alertmanager, recu "firing" en base rattache a l'incident ; pour chaque incident resolu
#   recemment et deja notifie : recu "resolved".
#
# Usage sur node0 : bash live-check.sh            (code de sortie 0 = tout OK, 1 = au moins un ECHEC)
# Un incident tout juste ouvert est "EN ATTENTE" (pas un echec) pendant GRACE_S secondes : la
# notification part apres l'evaluation Prometheus (<= 30 s) et le group_wait d'Alertmanager (30 s).
set -uo pipefail
umask 077

API_URL="${API_URL:-http://127.0.0.1:8000}"
PROM_URL="${PROM_URL:-http://127.0.0.1:9090}"
AM_URL="${AM_URL:-http://127.0.0.1:9093}"
# Destination exacte que Prometheus doit utiliser (nom du service sur le reseau Docker de M1) :
# meme port ne suffit pas, un autre Alertmanager sur 9093 serait un faux positif.
AM_TARGET="${AM_TARGET:-alertmanager:9093}"
SECRETS="${SECRETS:-/srv/aiops/secrets}"
DOCKER="${DOCKER-sudo -n docker}"                       # vide = pas de controle des conteneurs
PYRUN="${PYRUN-${DOCKER:+$DOCKER exec -i aiops-m4-aiops-api-1 python -}}"   # vide = pas de controle en base
GRACE_S="${GRACE_S:-180}"
RESOLVED_GRACE_S="${RESOLVED_GRACE_S:-420}"            # group_interval (5 min) + marge

FAILS=0
ok()   { echo "  OK      $*"; }
ko()   { echo "  ECHEC   $*"; FAILS=$((FAILS + 1)); }
info() { echo "  INFO    $*"; }
step() { printf '\n== %s\n' "$*"; }

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

get()  { curl -fsS -m 10 "$1"; }
# Jeton par l'entree standard (-K -) : jamais visible dans la liste des processus ni affiche.
rget() { printf 'header = "Authorization: Bearer %s"\n' "$(cat "$SECRETS/aiops_read_token")" \
           | curl -fsS -m 10 -K - "$API_URL$1"; }
code() { curl -s -o /dev/null -m 10 -w '%{http_code}' "$1"; }

echo "Verification de la chaine de notification M4 ($(date -u +%Y-%m-%dT%H:%M:%SZ))"

step "1. services M4"
if [ -n "$DOCKER" ]; then
    for c in aiops-m4-aiops-api-1 aiops-m4-incident-worker-1 aiops-m4-alertmanager-1 aiops-m4-grafana-1; do
        state=$($DOCKER inspect -f '{{.State.Status}} restarts={{.RestartCount}}' "$c" 2>/dev/null || echo absent)
        case "$state" in running*) ok "$c : $state" ;; *) ko "$c : $state" ;; esac
    done
    # Fichiers lus par les conteneurs = ceux de la version deployee (sinon : ancien dossier monte).
    # Un fichier attendu ABSENT (kit incomplet, montage manquant, conteneur illisible) est un ECHEC :
    # l'ignorer donnerait un faux "OK" (revue de #98).
    ROOT="${ROOT:-/srv/aiops/m4/project}"
    expected="aiops-m4-alertmanager-1|/etc/alertmanager/alertmanager.yml|$ROOT/alerts/alertmanager.yml"
    n_dash=0
    for f in "$ROOT"/dashboards/dashboards/*.json; do
        [ -e "$f" ] || break    # aucun tableau : le motif reste tel quel, compte = 0 -> ECHEC plus bas
        expected="$expected
aiops-m4-grafana-1|/var/lib/grafana/dashboards/${f##*/}|$f"
        n_dash=$((n_dash + 1))
    done
    stale=""
    missing=""
    [ "$n_dash" -gt 0 ] || missing="$missing aucun-tableau-dans-$ROOT/dashboards/dashboards"
    while IFS='|' read -r c inside host; do
        if [ ! -f "$host" ]; then
            missing="$missing kit:$host"
            continue
        fi
        if ! a=$(set -o pipefail; $DOCKER exec "$c" cat "$inside" 2>/dev/null | sha256sum | cut -d' ' -f1); then
            missing="$missing $c:$inside"
            continue
        fi
        b=$(sha256sum < "$host" | cut -d' ' -f1)
        [ "$a" = "$b" ] || stale="$stale ${host##*/}"
    done <<< "$expected"
    [ -z "$missing" ] || ko "fichiers attendus absents :$missing (kit incomplet ou montage manquant : redeployer avec deploy.sh)"
    [ -z "$stale" ] || ko "fichiers montes differents de la version deployee :$stale (redeployer avec deploy.sh)"
    if [ -z "$missing" ] && [ -z "$stale" ]; then
        ok "Alertmanager et Grafana lisent les fichiers de la version deployee (configuration + $n_dash tableaux)"
    fi
else
    info "controle des conteneurs saute (DOCKER vide)"
fi

step "2. API"
c=$(code "$API_URL/ready"); [ "$c" = 200 ] && ok "/ready -> 200" || ko "/ready -> $c (base illisible ? guide operateur 3.2)"
if get "$API_URL/metrics" > "$TMP/metrics" 2>/dev/null; then
    if awk '$1 == "aiops_source_up" && $2 + 0 == 1 { found = 1 } END { exit !found }' "$TMP/metrics"; then
        ok "aiops_source_up = 1"
    else
        ko "aiops_source_up different de 1 (source illisible)"
    fi
else
    ko "/metrics illisible"; : > "$TMP/metrics"
fi
c=$(code "$API_URL/api/v1/incidents?limit=1"); [ "$c" = 401 ] && ok "lecture sans jeton -> 401" || ko "lecture sans jeton -> $c (401 attendu)"

step "3. Prometheus (configuration de M1)"
c=$(code "$PROM_URL/-/ready"); [ "$c" = 200 ] && ok "Prometheus pret" || ko "Prometheus -> $c"
get "$PROM_URL/api/v1/targets?scrapePool=aiops-api&state=active" > "$TMP/targets.json" 2>/dev/null || echo '{}' > "$TMP/targets.json"
get "$PROM_URL/api/v1/rules?type=alert" > "$TMP/rules.json" 2>/dev/null || echo '{}' > "$TMP/rules.json"
get "$PROM_URL/api/v1/alertmanagers" > "$TMP/ams.json" 2>/dev/null || echo '{}' > "$TMP/ams.json"
python3 - "$TMP" "$AM_TARGET" <<'PY' || FAILS=$((FAILS + $?))
import json, sys, urllib.parse
tmp, am_target = sys.argv[1], sys.argv[2]
fails = 0
def load(name):
    try:
        with open(f"{tmp}/{name}") as f:
            return json.load(f).get("data") or {}
    except ValueError:
        return {}
def ok(m): print("  OK      " + m)
def ko(m):
    global fails
    fails += 1
    print("  ECHEC   " + m)
def wait(m):
    print("  ATTENTE " + m)
    open(f"{tmp}/waits", "a").write("1\n")
# Prometheus vient de (re)demarrer : cible pas encore lue, regles pas encore evaluees -> ATTENTE.
targets = load("targets.json").get("activeTargets", [])
if not targets:
    ko("Prometheus n'a pas de cible aiops-api : activation par M1 pas encore faite ?")
else:
    health = {t.get("health") for t in targets}
    if health == {"up"}:
        ok("Prometheus lit /metrics de l'API (cible up)")
    elif "down" in health:
        err = "; ".join(t.get("lastError", "") for t in targets if t.get("health") == "down")
        ko(f"cible aiops-api down : {err}")
    else:
        wait("cible aiops-api pas encore lue (Prometheus vient de demarrer ?) : relancer dans 30 s")
expected = {"AIOpsIncidentActive", "AIOpsIncidentSourceDown", "AIOpsApiDown"}
rules = {r["name"]: r for g in load("rules.json").get("groups", []) for r in g.get("rules", [])}
missing = sorted(expected - rules.keys())
bad = sorted(n for n in expected & rules.keys() if rules[n].get("health") == "err")
pending = sorted(n for n in expected & rules.keys() if rules[n].get("health") == "unknown")
if missing:
    ko("regles M4 absentes : " + ", ".join(missing))
elif bad:
    ko("regles M4 en erreur : " + "; ".join(f"{n} ({rules[n].get('lastError', '')})" for n in bad))
elif pending:
    wait("regles M4 chargees, pas encore evaluees : relancer dans 30 s")
else:
    ok("3 regles M4 chargees et saines")
active = [urllib.parse.urlsplit(a.get("url", "")).netloc for a in load("ams.json").get("activeAlertmanagers", [])]
others = sorted(set(active) - {am_target})
if am_target in active:
    ok(f"Prometheus envoie ses alertes a {am_target}" + (f" (et aussi a : {', '.join(others)})" if others else ""))
elif active:
    ko(f"Prometheus envoie ses alertes a {', '.join(sorted(set(active)))}, pas a {am_target}")
else:
    # une configuration statique est active des que Prometheus est pret : pas de cas "en attente"
    ko("Prometheus n'envoie ses alertes a aucun Alertmanager (bloc alerting de M1 absent ?)")
sys.exit(fails)
PY

step "4. Alertmanager"
c=$(code "$AM_URL/-/ready"); [ "$c" = 200 ] && ok "Alertmanager pret" || ko "Alertmanager -> $c"

step "5. incidents et notifications"
inc_ok=1
for status in open unknown resolved; do
    rget "/api/v1/incidents?status=$status&limit=500" > "$TMP/inc-$status.json" 2>/dev/null || { inc_ok=0; break; }
done
if [ "$inc_ok" != 1 ]; then
    ko "lecture des incidents impossible (jeton ou API)"
else
    ids=$(python3 - "$TMP" <<'PY'
import json, re, sys
tmp = sys.argv[1]
ids = []
for s in ("open", "unknown", "resolved"):
    for i in json.load(open(f"{tmp}/inc-{s}.json"))["items"]:
        if re.fullmatch(r"[0-9a-f-]{36}", i["incident_id"]):
            ids.append(i["incident_id"])
print(",".join(ids))
PY
)
    echo '{}' > "$TMP/db.json"
    if [ -n "$PYRUN" ]; then
        # Requete en LECTURE SEULE avec le compte de l'API (droits SELECT) ; seuls des comptes sortent.
        $PYRUN > "$TMP/db.json" 2> "$TMP/db.err" <<PY || { ko "lecture des notifications en base impossible"; echo '{}' > "$TMP/db.json"; }
import json, os, psycopg
ids = [x for x in "$ids".split(",") if x]
with psycopg.connect(open(os.environ["AIOPS_DATABASE_URL_FILE"]).read().strip(), connect_timeout=5) as c:
    c.read_only = True
    rows = c.execute(
        "SELECT incident_id::text, count(*) FILTER (WHERE status = 'firing'),"
        " count(*) FILTER (WHERE status = 'resolved') FROM notifications"
        " WHERE incident_id = ANY(%s::uuid[]) GROUP BY incident_id", (ids,)).fetchall()
    unlinked = c.execute(
        "SELECT count(*) FROM notifications WHERE incident_id IS NULL"
        " AND received_at > now() - interval '24 hours'").fetchone()[0]
print(json.dumps({"receipts": {r[0]: [r[1], r[2]] for r in rows}, "unlinked_24h": unlinked}))
PY
    else
        info "controle en base saute (PYRUN vide)"
    fi
    python3 - "$TMP" "$PROM_URL" "$AM_URL" "$GRACE_S" "$RESOLVED_GRACE_S" <<'PY' || FAILS=$((FAILS + $?))
import json, sys, urllib.parse, urllib.request
from datetime import datetime, timezone
tmp, prom, am, grace, rgrace = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4]), int(sys.argv[5])
now = datetime.now(timezone.utc)
fails = 0
def ok(m): print("  OK      " + m)
def wait(m):
    print("  ATTENTE " + m)
    open(f"{tmp}/waits", "a").write("1\n")
def info(m): print("  INFO    " + m)
def ko(m):
    global fails
    fails += 1
    print("  ECHEC   " + m)
def http_json(url):
    with urllib.request.urlopen(url, timeout=10) as r:
        return json.load(r)
def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))
inc = {s: json.load(open(f"{tmp}/inc-{s}.json"))["items"] for s in ("open", "unknown", "resolved")}
db = json.load(open(f"{tmp}/db.json"))
have_db = "receipts" in db
receipts = db.get("receipts", {})
metrics = open(f"{tmp}/metrics").read()
try:
    q = urllib.parse.quote('ALERTS{alertname="AIOpsIncidentActive",alertstate="firing"}')
    prom_alerts = [r["metric"] for r in http_json(f"{prom}/api/v1/query?query={q}")["data"]["result"]]
except Exception:
    prom_alerts = None
try:
    am_alerts = [a["labels"] for a in http_json(f"{am}/api/v2/alerts?active=true&silenced=false&inhibited=false")
                 if a["labels"].get("alertname") == "AIOpsIncidentActive"]
except Exception:
    am_alerts = None
active = inc["open"] + inc["unknown"]
print(f"  {len(inc['open'])} incident(s) open, {len(inc['unknown'])} unknown, "
      f"{len(inc['resolved'])} resolu(s) (500 derniers au plus)")
if not active:
    info("aucun incident actif : rien a notifier (la chaine est prete si les sections 1 a 4 sont OK)")
for i in active:
    key = f"{i['target_id']} {i['type']} ({i['status']}, {i['incident_id'][:8]})"
    age = (now - ts(i["opened_at"])).total_seconds()
    series = any(line.startswith("aiops_incident_active{") and f'target_id="{i["target_id"]}"' in line
                 and f'type="{i["type"]}"' in line for line in metrics.splitlines())
    match = lambda labels: labels.get("target_id") == i["target_id"] and labels.get("type") == i["type"]
    in_prom = prom_alerts is not None and any(match(a) for a in prom_alerts)
    in_am = am_alerts is not None and any(match(a) for a in am_alerts)
    firing = receipts.get(i["incident_id"], [0, 0])[0]
    steps = [("serie /metrics", series), ("alerte Prometheus", in_prom), ("alerte Alertmanager", in_am)]
    if have_db:
        steps.append(("recu firing en base", firing >= 1))
    missing = [name for name, good in steps if not good]
    if not missing:
        ok(f"{key} : " + " -> ".join(name for name, _ in steps))
    elif age < grace:
        wait(f"{key} ouvert il y a {age:.0f} s : manque encore {', '.join(missing)} (normal avant {grace} s)")
    else:
        ko(f"{key} ouvert il y a {age:.0f} s : manque {', '.join(missing)}")
for i in inc["resolved"]:
    if not i.get("resolved_at") or not have_db:
        continue
    firing, resolved = receipts.get(i["incident_id"], [0, 0])
    since = (now - ts(i["resolved_at"])).total_seconds()
    if firing == 0 or since > 7200:
        continue  # jamais notifie (trop court) ou trop ancien pour ce controle
    key = f"{i['target_id']} {i['type']} (resolu, {i['incident_id'][:8]})"
    if resolved >= 1:
        ok(f"{key} : recu resolved en base")
    elif since < rgrace:
        wait(f"{key} resolu il y a {since:.0f} s : recu resolved attendu avant {rgrace} s")
    else:
        ko(f"{key} resolu il y a {since:.0f} s sans recu resolved")
if have_db and db.get("unlinked_24h"):
    info(f"{db['unlinked_24h']} recu(s) sans incident sur 24 h (alerte sans incident correspondant : a examiner)")
if prom_alerts is None or am_alerts is None:
    ko("lecture des alertes Prometheus ou Alertmanager impossible")
sys.exit(fails)
PY
fi

step "bilan"
WAITS=$(cat "$TMP/waits" 2>/dev/null | wc -l)
if [ "$FAILS" = 0 ] && [ "$WAITS" -gt 0 ]; then
    echo "CHAINE DE NOTIFICATION M4 : OK, $WAITS point(s) EN ATTENTE (normal juste apres un changement : relancer dans 1 a 5 min)"
elif [ "$FAILS" = 0 ]; then
    echo "CHAINE DE NOTIFICATION M4 : OK"
else
    echo "CHAINE DE NOTIFICATION M4 : $FAILS ECHEC(S) (guide operateur, section 4.2)"
    exit 1
fi
