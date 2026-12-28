#!/usr/bin/env bash
# Fait executer CHAQUE requete de CHAQUE tableau par le vrai Grafana (API /api/ds/query), avec les
# vraies sources de donnees, sans rien enregistrer : aucun tableau importe, aucune donnee ecrite.
# Detecte ce que les tests ne peuvent pas voir : macro inconnue de Grafana, SQL ou PromQL refuse,
# source introuvable, droits du role aiops_grafana.
#
# Usage sur node0 : bash grafana-check.sh [dossier des tableaux JSON]
#   (defaut : les tableaux deployes, /srv/aiops/m4/project/dashboards/dashboards)
# Code de sortie 0 = toutes les requetes acceptees ; 1 = au moins une erreur.
set -euo pipefail
umask 077
DIR="${1:-/srv/aiops/m4/project/dashboards/dashboards}"
GRAFANA_URL="${GRAFANA_URL:-http://127.0.0.1:3000}"
PASSWORD_FILE="${PASSWORD_FILE:-/srv/aiops/secrets/grafana_admin_password}"
RANGE="${RANGE:-now-7d}"

[ -d "$DIR" ] || { echo "dossier introuvable : $DIR" >&2; exit 1; }
[ -r "$PASSWORD_FILE" ] || { echo "mot de passe Grafana illisible : $PASSWORD_FILE" >&2; exit 1; }

# Identifiants par l'entree standard de curl (-K -) : jamais sur la ligne de commande ni a l'ecran.
gpost() {
    { printf 'user = "admin:%s"\n' "$(cat "$PASSWORD_FILE")"; printf 'data-binary = "@%s"\n' "$1"; } |
        curl -sS -m 60 -K - -H 'Content-Type: application/json' -X POST "$GRAFANA_URL/api/ds/query"
}

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

echo "Verification des requetes dans le vrai Grafana ($GRAFANA_URL), periode $RANGE -> now, tableaux : $DIR"
python3 - "$DIR" "$TMP" "$RANGE" <<'PY'
import json, pathlib, sys
src, tmp, rng = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3]
# Valeurs des variables, substituees comme le ferait l'interface (une cible reelle par variable).
VARS = {"${target:sqlstring}": "'s1.host'", "${metric:sqlstring}": "'cpu_pct'",
        "${hostname:sqlstring}": "'node0'", "$target": "s1.host", "$hostname": "node0", "$metric": "cpu_pct"}
def subst(text):
    for k in sorted(VARS, key=len, reverse=True):
        text = text.replace(k, VARS[k])
    return text
def panels(dash):
    for p in dash.get("panels", []):
        yield p
        yield from p.get("panels", [])
n = 0
for f in sorted(src.glob("*.json")):
    dash = json.loads(f.read_text(encoding="utf-8"))
    for p in panels(dash):
        for t in p.get("targets", []):
            ds = t.get("datasource") or p.get("datasource") or {}
            q = {"refId": t["refId"], "datasource": {"uid": ds.get("uid"), "type": ds.get("type")},
                 "intervalMs": 60000, "maxDataPoints": 500}
            if "rawSql" in t:
                q.update(rawSql=subst(t["rawSql"]), format=t.get("format", "table"), rawQuery=True)
            elif "expr" in t:
                q.update(expr=subst(t["expr"]), range=True)
            else:
                continue
            n += 1
            label = f"{dash['uid']} | {p.get('title') or '(sans titre)'} | {t['refId']}"
            (tmp / f"q{n:03d}.json").write_text(json.dumps({"from": rng, "to": "now", "queries": [q]}))
            (tmp / f"q{n:03d}.label").write_text(label)
print(f"  {n} requete(s) a verifier")
PY

fails=0
for q in "$TMP"/q*.json; do
    label=$(cat "${q%.json}.label")
    if ! gpost "$q" > "$q.out" 2> "$q.err"; then
        echo "  ECHEC   $label : Grafana injoignable"; fails=$((fails + 1)); continue
    fi
    verdict=$(python3 - "$q.out" <<'PY'
import json, sys
try:
    res = json.load(open(sys.argv[1]))
except ValueError:
    print("ECHEC reponse illisible"); sys.exit()
if "results" not in res:
    print("ECHEC " + str(res.get("message", res))[:200]); sys.exit()
for r in res["results"].values():
    if r.get("error"):
        print("ECHEC " + str(r["error"])[:300]); sys.exit()
    rows = sum(len((fr.get("data", {}).get("values") or [[]])[0]) for fr in r.get("frames", []))
    print(f"OK {rows} point(s)" + ("  (aucune donnee sur la periode)" if rows == 0 else ""))
PY
)
    case "$verdict" in
        OK*) echo "  OK      $label : ${verdict#OK }" ;;
        *)   echo "  ECHEC   $label : ${verdict#ECHEC }"; fails=$((fails + 1)) ;;
    esac
done

if [ "$fails" = 0 ]; then
    echo "GRAFANA : TOUTES LES REQUETES ACCEPTEES"
else
    echo "GRAFANA : $fails REQUETE(S) EN ECHEC"
    exit 1
fi
