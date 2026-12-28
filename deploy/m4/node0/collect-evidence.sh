#!/usr/bin/env bash
# shellcheck disable=SC2086  # $DOCKER et $PYRUN sont des commandes a plusieurs mots (decoupage voulu).
# shellcheck disable=SC2094  # SHA256SUMS est exclu de la liste (find ! -name) avant d'etre ecrit.
# Archive de preuves M4 sur node0, EN LECTURE SEULE, SANS AUCUN SECRET : a lancer apres la demo
# (et avant la fin de l'acces aux serveurs) pour garder une trace verifiable du fonctionnement reel.
#
#   meta/        commit deploye, conteneurs, images, versions
#   api/         /health, /ready, /metrics, incidents (open, unknown, resolved), derniers resultats ML
#   db/          resume en base (comptes, 100 derniers recus SANS leur contenu complet, historique, curseur)
#   prometheus/  cible aiops-api, regles, alertes, Alertmanager declare, version
#   alertmanager/ etat (configuration chargee) et alertes
#   logs/        1000 dernieres lignes des 4 services M4 (deja filtres)
#   live-check.txt  sortie de live-check.sh ; SHA256SUMS  empreinte de chaque fichier
#
# Avant d'archiver, chaque fichier est controle : aucun jeton, aucun mot de passe (API, Grafana,
# comptes PostgreSQL de M4). Une seule trace trouvee -> archive detruite, code 1.
# Usage sur node0 : bash collect-evidence.sh   -> /tmp/m4-evidence-<date>.tar.gz (a recuperer par scp)
set -euo pipefail
umask 077

API_URL="${API_URL:-http://127.0.0.1:8000}"
PROM_URL="${PROM_URL:-http://127.0.0.1:9090}"
AM_URL="${AM_URL:-http://127.0.0.1:9093}"
SECRETS="${SECRETS:-/srv/aiops/secrets}"
ROOT="${ROOT:-/srv/aiops/m4/project}"
DOCKER="${DOCKER-sudo -n docker}"
PYRUN="${PYRUN-${DOCKER:+$DOCKER exec -i aiops-m4-aiops-api-1 python -}}"
OUTDIR="${OUTDIR:-/tmp}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

STAMP=$(date -u +%Y%m%dT%H%M%SZ)
NAME="m4-evidence-$STAMP"
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
E="$WORK/$NAME"
mkdir -p "$E"/{meta,api,db,prometheus,alertmanager,logs}

note() { echo "  $*"; }
# Une source illisible n'arrete pas la collecte : le fichier contient l'erreur (c'est aussi une preuve).
save() {  # $1 = fichier, $2... = commande
    local f="$1"; shift
    if ! "$@" > "$E/$f" 2> "$E/$f.err"; then note "illisible : $f (voir $f.err)"; fi
    [ -s "$E/$f.err" ] || rm -f "$E/$f.err"
}
get()  { curl -fsS -m 15 "$1"; }
# Jeton par l'entree standard (-K -) : jamais visible dans la liste des processus ni ecrit.
rget() { printf 'header = "Authorization: Bearer %s"\n' "$(cat "$SECRETS/aiops_read_token")" \
           | curl -fsS -m 15 -K - "$API_URL$1"; }

echo "Collecte des preuves M4 -> $NAME"

# --- meta
{
    echo "collected_utc: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
    echo "host: $(hostname)"
    echo "deployed_commit: $(cat "$ROOT/DEPLOYED_COMMIT" 2>/dev/null || echo inconnu)"
} > "$E/meta/meta.txt"
if [ -n "$DOCKER" ]; then
    save meta/containers.txt $DOCKER ps -a --format '{{.Names}} | {{.Image}} | {{.Status}} | {{.Ports}}'
    save meta/m4-images.txt $DOCKER inspect -f '{{.Name}} {{.Image}} {{.Config.Image}} restarts={{.RestartCount}} started={{.State.StartedAt}}' \
        aiops-m4-aiops-api-1 aiops-m4-incident-worker-1 aiops-m4-alertmanager-1 aiops-m4-grafana-1
fi

# --- API
save api/health.json get "$API_URL/health"
save api/ready.json get "$API_URL/ready"
save api/metrics.txt get "$API_URL/metrics"
for s in open unknown resolved; do save "api/incidents-$s.json" rget "/api/v1/incidents?status=$s&limit=500"; done
save api/results-latest.json rget "/api/v1/results?limit=200"

# --- base (lecture seule, compte de l'API ; contenu des alertes limite aux libelles utiles)
if [ -n "$PYRUN" ]; then
    save db/summary.json $PYRUN <<'PY'
import json, os, psycopg
def rows(c, sql):
    cur = c.execute(sql)
    names = [d.name for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]
with psycopg.connect(open(os.environ["AIOPS_DATABASE_URL_FILE"]).read().strip(), connect_timeout=5) as c:
    c.read_only = True
    out = {
        "incidents_by_status_type": rows(c, "SELECT status, type, count(*) AS n FROM incidents GROUP BY 1, 2 ORDER BY 1, 2"),
        "notifications_by_status": rows(c, "SELECT status, count(*) AS n, count(incident_id) AS linked,"
                                           " min(received_at) AS first, max(received_at) AS last"
                                           " FROM notifications GROUP BY 1 ORDER BY 1"),
        "last_notifications": rows(c, "SELECT received_at, status, incident_id,"
                                      " payload->'alert'->'labels'->>'alertname' AS alertname,"
                                      " payload->'alert'->'labels'->>'target_id' AS target_id,"
                                      " payload->'alert'->'labels'->>'type' AS type,"
                                      " payload->'alert'->'labels'->>'severity' AS severity,"
                                      " payload->'alert'->>'startsAt' AS starts_at,"
                                      " payload->'alert'->>'endsAt' AS ends_at"
                                      " FROM notifications ORDER BY received_at DESC LIMIT 100"),
        "last_incident_events": rows(c, "SELECT ts, incident_id, event, from_status, to_status, reason, created_at"
                                        " FROM incident_events ORDER BY event_id DESC LIMIT 300"),
        "worker_cursor": rows(c, "SELECT source, committed_until, updated_at FROM cursors"),
    }
print(json.dumps(out, indent=2, default=str))
PY
else
    note "base sautee (PYRUN vide)"
fi

# --- Prometheus (M1) et Alertmanager
save prometheus/buildinfo.json get "$PROM_URL/api/v1/status/buildinfo"
save prometheus/targets-aiops-api.json get "$PROM_URL/api/v1/targets?scrapePool=aiops-api"
save prometheus/rules.json get "$PROM_URL/api/v1/rules"
save prometheus/alerts.json get "$PROM_URL/api/v1/alerts"
save prometheus/alertmanagers.json get "$PROM_URL/api/v1/alertmanagers"
save alertmanager/status.json get "$AM_URL/api/v2/status"
save alertmanager/alerts.json get "$AM_URL/api/v2/alerts"

# --- journaux (les services M4 filtrent deja les secrets ; controle ci-dessous quand meme)
if [ -n "$DOCKER" ]; then
    for c in aiops-m4-aiops-api-1 aiops-m4-incident-worker-1 aiops-m4-alertmanager-1 aiops-m4-grafana-1; do
        save "logs/$c.log" $DOCKER logs --timestamps --tail 1000 "$c"
        # docker logs ecrit aussi sur la sortie d'erreur : les deux vont dans le meme journal
        if [ -f "$E/logs/$c.log.err" ]; then cat "$E/logs/$c.log.err" >> "$E/logs/$c.log"; rm -f "$E/logs/$c.log.err"; fi
    done
fi

# --- verification de la chaine au moment de la collecte
bash "$HERE/live-check.sh" > "$E/live-check.txt" 2>&1 || true
note "live-check : $(tail -n 1 "$E/live-check.txt")"

# --- controle des secrets (valeurs lues ici, jamais affichees ; mot de passe extrait des URL)
if ! python3 - "$SECRETS" "$E" <<'PY'; then
import os, sys, urllib.parse
secrets_dir, root = sys.argv[1], sys.argv[2]
values = set()
for name in os.listdir(secrets_dir):
    path = os.path.join(secrets_dir, name)
    if not os.path.isfile(path):
        continue
    try:
        text = open(path, encoding="utf-8").read()
    except (OSError, UnicodeDecodeError):
        continue
    for line in text.splitlines():
        line = line.strip()
        if "://" in line:
            pw = urllib.parse.urlsplit(line).password
            if pw:
                values.update({pw, urllib.parse.unquote(pw)})
        elif "PASSWORD=" in line:
            values.add(line.split("=", 1)[1])
        elif line and "=" not in line and " " not in line:
            values.add(line)  # fichier qui ne contient qu'un jeton / mot de passe
values = {v for v in values if len(v) >= 8 and v != "change-me"}
leaks = []
for d, _, files in os.walk(root):
    for f in files:
        data = open(os.path.join(d, f), "rb").read().decode("utf-8", "replace")
        if any(v in data for v in values):
            leaks.append(os.path.relpath(os.path.join(d, f), root))
if leaks:
    print("SECRET TROUVE dans : " + ", ".join(sorted(leaks)))
    sys.exit(1)
print(f"  controle des secrets : {len(values)} valeur(s) cherchee(s), 0 trouvee")
PY
    echo "ARRET : archive detruite (aucune preuve ne doit contenir de secret)"
    exit 1
fi

( cd "$E" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS )
ARCHIVE="$OUTDIR/$NAME.tar.gz"
tar -czf "$ARCHIVE" -C "$WORK" "$NAME"
chmod 600 "$ARCHIVE"
echo "ARCHIVE PRETE : $ARCHIVE ($(du -h "$ARCHIVE" | cut -f1), $(wc -l < "$E/SHA256SUMS") fichiers)"
echo "Recuperer depuis le PC : scp -i <cle> rssp@<node0>:$ARCHIVE ."
