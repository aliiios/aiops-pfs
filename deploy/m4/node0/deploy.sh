#!/usr/bin/env bash
# Deploiement de M4 sur node0 : kit, secrets (generes ici ou saisis ici, jamais transmis),
# image API, verification des comptes PostgreSQL, DEMARRAGE et verifications en direct.
# Ne modifie ni M1 (/srv/aiops/project, Prometheus) ni M2 : les services M4 rejoignent seulement
# leurs reseaux. Relancable : un secret existant n'est jamais ecrase (sauf RESET_DB_SECRETS=1) ;
# la version precedente du kit est gardee a cote.
# Usage (depuis le PC, voir deploy/m4/README.md section 8) : copier le kit (git archive) dans
# /tmp/m4-kit.tar.gz de node0, en extraire ce script, puis  bash /tmp/deploy.sh <commit>
#   RESET_DB_SECRETS=1 bash ... : ressaisir les mots de passe PostgreSQL (ex. faute de frappe).
set -euo pipefail
umask 077
COMMIT="${1:?commit attendu en argument}"
KIT=/tmp/m4-kit.tar.gz
ROOT=/srv/aiops/m4/project
SECRETS=/srv/aiops/secrets
PGDB="${PGDB:-aiops}"
NET=aiops-m2-s1_data_network
die() { echo "ARRET : $*" >&2; exit 1; }
step() { echo; echo "== $*"; }

step "1. kit $COMMIT"
[ -s "$KIT" ] || die "$KIT absent (scp depuis le PC)"
tar -tzf "$KIT" >/dev/null || die "archive illisible"
mkdir -p /srv/aiops/m4
STAGE=$(mktemp -d /srv/aiops/m4/.kit-XXXXXX)
tar -xzf "$KIT" -C "$STAGE"
# Une archive faite sous Windows peut contenir des fins de ligne CRLF : scripts et .env casses.
crlf=$(grep -rlI $'\r$' "$STAGE" --include='*.sh' --include='*.yml' --include='*.example' --include='Dockerfile' || true)
if [ -n "$crlf" ]; then
    rm -rf "$STAGE"
    die "archive en CRLF (ex. ${crlf%%$'\n'*}) : la refaire avec  git -c core.autocrlf=false archive ..."
fi
for f in api/Dockerfile deploy/m4/compose.yml alerts/alertmanager.yml dashboards/dashboards; do
    [ -e "$STAGE/$f" ] || { rm -rf "$STAGE"; die "fichier manquant dans le kit : $f"; }
done
if [ -d "$ROOT" ]; then
    prev="$ROOT.prev-$(date -u +%Y%m%dT%H%M%SZ)"
    mv "$ROOT" "$prev" && echo "version precedente gardee : $prev"
fi
mv "$STAGE" "$ROOT" && rm -f "$KIT"
chmod -R u=rwX,go=rX "$ROOT"          # lisible par Grafana / Alertmanager (montages en lecture)
echo "$COMMIT" > "$ROOT/DEPLOYED_COMMIT"
echo "kit OK : $(find "$ROOT" -type f | wc -l) fichiers, fins de ligne Unix"

step "2. secrets generes ici (jamais transmis)"
mkdir -p "$SECRETS" && chmod 700 "$SECRETS"
new_secret() {
    if [ -s "$SECRETS/$1" ]; then echo "$1 : existe deja (garde)"; return; fi
    printf '%s' "$(openssl rand -hex "$2")" > "$SECRETS/$1"
    chmod 444 "$SECRETS/$1"
    echo "$1 : cree"
}
new_secret aiops_webhook_token 32
new_secret aiops_read_token 32        # role "read" (issue #28), distinct du webhook
new_secret grafana_admin_password 16
if [ "${RESET_DB_SECRETS:-0}" = 1 ]; then
    rm -f "$SECRETS/aiops_api_database_url" "$SECRETS/m4.env"
    echo "RESET_DB_SECRETS=1 : mots de passe PostgreSQL a ressaisir"
fi
# Fichier de configuration (hors kit, garde entre deux deploiements), nettoye des \r.
if [ ! -f "$SECRETS/m4.env" ]; then
    tr -d '\r' < "$ROOT/deploy/m4/env.example" > "$SECRETS/m4.env"
    chmod 600 "$SECRETS/m4.env"
    echo "m4.env : cree depuis env.example"
fi
sed -i 's/\r$//' "$SECRETS/m4.env"
ln -sfn "$SECRETS/m4.env" "$ROOT/deploy/m4/.env"

step "3. image API (construite ici a partir du kit)"
cd "$ROOT"
TAG=$(echo "$COMMIT" | cut -c1-12)
sudo -n docker build -q -f api/Dockerfile -t "aiops-api:$TAG" -t aiops-api:dev . >/dev/null
test "$(sudo -n docker run --rm --entrypoint id aiops-api:dev -u)" = "10001" || die "l'image tourne en root"
if sudo -n docker run --rm aiops-api:dev python -c "import pytest" >/dev/null 2>&1; then die "pytest dans l'image"; fi
sudo -n docker run --rm -e PYTHONPATH=/app/api/src aiops-api:dev python -c "
import importlib, pkgutil, aiops_api
n = [m.name for m in pkgutil.walk_packages(aiops_api.__path__, 'aiops_api.') if not m.name.endswith('__main__')]
[importlib.import_module(x) for x in n]
from aiops_api.worker.incident_worker import AVAILABILITY
print(len(n), 'modules OK, availability present')"
echo "image aiops-api:$TAG (= aiops-api:dev) : utilisateur 10001, sans outils de dev"

step "4. images officielles epinglees"
sudo -n docker pull -q prom/alertmanager:v0.35.1
sudo -n docker pull -q grafana/grafana:13.3.0
sudo -n docker run --rm -v "$ROOT/alerts:/etc/alertmanager:ro" --entrypoint amtool \
    prom/alertmanager:v0.35.1 check-config /etc/alertmanager/alertmanager.yml | tail -2

step "5. comptes PostgreSQL (saisis ici, testes depuis le reseau data comme les services)"
ask() {  # saisie masquee, jamais affichee ni ecrite dans l'historique
    local pw
    read -r -s -p "$1 : " pw < /dev/tty; echo > /dev/tty
    printf '%s' "$pw"
}
check_api() {  # $1 = fichier contenant l'URL
    sudo -n docker run --rm --network "$NET" -v "$1:/run/secrets/db:ro" --entrypoint python aiops-api:dev -c "
import psycopg
c = psycopg.connect(open('/run/secrets/db').read().strip(), connect_timeout=5)
user, member = c.execute(\"select current_user, pg_has_role(current_user, 'aiops_api', 'member')\").fetchone()
tables = c.execute(\"select to_regclass('public.incident_events') is not null, to_regclass('public.cursors') is not null\").fetchone()
assert member, 'compte API pas membre de aiops_api'
assert all(tables), 'migration 005 absente'
print('API :', user, '-> membre de aiops_api, tables M4 presentes')"
}
check_grafana() {  # $1 = fichier env
    sudo -n docker run --rm --network "$NET" --env-file "$1" --entrypoint python aiops-api:dev -c "
import os, psycopg
host, port = os.environ['AIOPS_PG_HOST'].split(':')
c = psycopg.connect(host=host, port=int(port), dbname='$PGDB', user=os.environ['AIOPS_PG_GRAFANA_USER'],
                    password=os.environ['AIOPS_PG_GRAFANA_PASSWORD'], connect_timeout=5)
c.execute('select count(*) from v_incident_events').fetchone()
print('Grafana :', os.environ['AIOPS_PG_GRAFANA_USER'], '-> lecture des vues OK')"
}
# --- compte API
if [ -s "$SECRETS/aiops_api_database_url" ]; then
    check_api "$SECRETS/aiops_api_database_url" || die "URL enregistree refusee : relancer avec RESET_DB_SECRETS=1"
else
    ok=0
    for essai in 1 2 3; do
        pw=$(ask "Mot de passe PostgreSQL de aiops_api_svc (essai $essai/3)")
        [ -n "$pw" ] || { echo "vide, recommencer"; continue; }
        # mot de passe par l'entree standard (printf est interne a bash) : jamais visible dans ps
        enc=$(printf '%s' "$pw" | python3 -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.stdin.read(), safe=""))')
        tmp=$(mktemp "$SECRETS/.db-XXXXXX")
        printf 'postgresql://aiops_api_svc:%s@postgres:5432/%s' "$enc" "$PGDB" > "$tmp"
        chmod 444 "$tmp"
        unset pw enc
        if err=$(check_api "$tmp" 2>&1); then echo "$err"; mv "$tmp" "$SECRETS/aiops_api_database_url"; ok=1; break; fi
        rm -f "$tmp"; echo "refuse : $(printf '%s\n' "$err" | grep -E 'FATAL|Error|assert' | tail -1)"
    done
    [ "$ok" = 1 ] || die "aiops_api_svc refuse 3 fois : verifier le mot de passe avec M2"
fi
# --- compte Grafana
if grep -qx 'AIOPS_PG_GRAFANA_PASSWORD=change-me' "$SECRETS/m4.env"; then
    ok=0
    for essai in 1 2 3; do
        GPW=$(ask "Mot de passe PostgreSQL de aiops_grafana_svc (essai $essai/3)")
        [ -n "$GPW" ] || { echo "vide, recommencer"; continue; }
        # compose (.env) et le provisioning Grafana transforment $ et # ; espaces et guillemets
        # changent aussi la valeur lue : le test passerait mais Grafana echouerait ensuite.
        case "$GPW" in *[\$\#\'\"\\\ ]*)
            unset GPW; echo "refuse : caracteres \$ # ' \" \\ ou espace interdits (modifies par compose/Grafana)"; continue;; esac
        tmp=$(mktemp "$SECRETS/.env-XXXXXX")
        GPW="$GPW" awk '/^AIOPS_PG_GRAFANA_PASSWORD=/ { print "AIOPS_PG_GRAFANA_PASSWORD=" ENVIRON["GPW"]; next } { print }' \
            "$SECRETS/m4.env" > "$tmp"
        unset GPW
        if err=$(check_grafana "$tmp" 2>&1); then echo "$err"; mv "$tmp" "$SECRETS/m4.env"; chmod 600 "$SECRETS/m4.env"; ok=1; break; fi
        rm -f "$tmp"; echo "refuse : $(printf '%s\n' "$err" | grep -E 'FATAL|Error|assert' | tail -1)"
    done
    [ "$ok" = 1 ] || die "aiops_grafana_svc refuse 3 fois : verifier le mot de passe avec M2"
else
    check_grafana "$SECRETS/m4.env" || die "mot de passe Grafana enregistre refuse : relancer avec RESET_DB_SECRETS=1"
fi

step "6. demarrage des services M4"
cd "$ROOT/deploy/m4"
sudo -n docker compose --env-file .env -f compose.yml config --quiet
# --force-recreate : le kit vient d'etre REMPLACE (ancien dossier renomme en .prev-...). Un conteneur
# deja en marche garde ses montages sur l'ANCIEN dossier (Grafana verrait les anciens tableaux,
# Alertmanager l'ancienne configuration). Recreer les 4 services est sans risque : le worker
# reprend a son curseur, l'API et Grafana redemarrent en quelques secondes.
sudo -n docker compose --env-file .env -f compose.yml up -d --force-recreate
wait_ok() { for _ in $(seq 1 40); do curl -fsS "$1" >/dev/null 2>&1 && return 0; sleep 3; done; return 1; }
show_logs() { sudo -n docker compose --env-file .env -f compose.yml logs --no-color --tail 30; }
wait_ok http://127.0.0.1:8000/ready || { show_logs; die "API pas prete (base ?)"; }
wait_ok http://127.0.0.1:9093/-/ready || { show_logs; die "Alertmanager pas pret"; }
wait_ok http://127.0.0.1:3000/api/health || { show_logs; die "Grafana pas pret"; }
echo "API /ready : $(curl -s http://127.0.0.1:8000/ready)"
# Preuve que les conteneurs lisent bien les fichiers de CETTE version (et non un ancien dossier).
check_mount() {  # $1 = conteneur, $2 = fichier dans le conteneur, $3 = fichier du kit deploye
    local inside expected
    [ -f "$3" ] || { show_logs; die "fichier du kit absent : $3"; }
    inside=$(sudo -n docker exec "$1" cat "$2" 2>/dev/null | sha256sum | cut -d' ' -f1) \
        || { show_logs; die "$1 ne peut pas lire $2 (montage manquant ?)"; }
    expected=$(sha256sum < "$3" | cut -d' ' -f1)
    [ "$inside" = "$expected" ] || { show_logs; die "$1 lit une autre version de $2 que le kit deploye"; }
}
check_mount aiops-m4-alertmanager-1 /etc/alertmanager/alertmanager.yml "$ROOT/alerts/alertmanager.yml"
for f in "$ROOT"/dashboards/dashboards/*.json; do
    [ -e "$f" ] || die "aucun tableau .json dans $ROOT/dashboards/dashboards"
    check_mount aiops-m4-grafana-1 "/var/lib/grafana/dashboards/$(basename "$f")" "$f"
done
echo "fichiers montes = version deployee (Alertmanager + $(find "$ROOT/dashboards/dashboards" -name '*.json' | wc -l) tableaux)"
# Identifiants Grafana passes a curl par l'entree standard (-K -) : jamais visibles dans ps.
gcurl() { printf 'user = "admin:%s"\n' "$(cat "$SECRETS/grafana_admin_password")" | curl -fsS -K - "http://127.0.0.1:3000$1"; }
echo "Grafana : $(gcurl '/api/search?type=dash-db&tag=aiops' | python3 -c 'import json,sys; print(len(json.load(sys.stdin)))') tableaux de bord AIOps"
# Preuve que Grafana joint vraiment ses sources (PostgreSQL de M2, Prometheus de M1).
for ds in aiops-postgres aiops-prometheus; do
    health=$(gcurl "/api/datasources/uid/$ds/health" 2>&1 | python3 -c 'import json,sys
try: d = json.load(sys.stdin); print(d.get("status"), "-", d.get("message"))
except Exception: print("ERREUR - reponse illisible")')
    echo "source Grafana $ds : $health"
    case "$health" in OK*) ;; *) show_logs; die "source Grafana $ds en echec";; esac
done
sleep 5
echo "--- worker (dernieres lignes)"
sudo -n docker compose --env-file .env -f compose.yml logs --no-color --tail 8 incident-worker
echo "--- derniers resultats ML en production"
# Jeton passe a curl par l'entree standard (-K -) : jamais visible dans la liste des processus.
printf 'header = "Authorization: Bearer %s"\n' "$(cat "$SECRETS/aiops_read_token")" \
  | curl -fsS -K - 'http://127.0.0.1:8000/api/v1/results?limit=3' | python3 -c '
import json, sys
items = json.load(sys.stdin).get("items", [])
lines = ["%s %s %s %s" % (i["window_end"], i["target_id"], i["metric"], i["method"]) for i in items]
print("\n".join(lines) if lines else "aucun resultat ML en base")'

code=$(curl -s -o /dev/null -w '%{http_code}' 'http://127.0.0.1:8000/api/v1/results?limit=1')
[ "$code" = 401 ] || die "lecture SANS jeton : HTTP $code au lieu de 401 (securite #28)"
echo "lecture SANS jeton : HTTP 401 (securite active)"

step "7. etat"
sudo -n docker ps --format '{{.Names}} | {{.Status}} | {{.Ports}}' | sort
echo "M4 DEMARRE (version $COMMIT). Prometheus de M1 non modifie (section 3 du README, avec M1)."
echo "Verification de la chaine : bash $ROOT/deploy/m4/node0/live-check.sh"
