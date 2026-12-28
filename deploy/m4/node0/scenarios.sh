#!/usr/bin/env bash
# shellcheck disable=SC2015  # "A && ok || ko" est sur : ok et ko reussissent toujours.
# Pannes reelles sur node0, limitees aux conteneurs M4 (docs/m4/failure-scenarios.md, scenarios 4 et 5).
# Ne touche NI la base de M2 (on coupe seulement le lien reseau du conteneur M4), NI Prometheus de M1.
# Quoi qu'il arrive (erreur, Ctrl+C), les conteneurs M4 sont reconnectes au reseau de la base.
# Usage sur node0 : bash scenarios.sh   (~5 min ; code de sortie 0 = TOUS OK)
set -u
# Pas de pipefail : chaque controle lit le resultat de grep -q, qui s'arrete des la 1re ligne trouvee
# (avec pipefail, l'ecrivain recevrait SIGPIPE et un controle reussi compterait comme un echec).

NET=aiops-m2-s1_data_network
API=aiops-m4-aiops-api-1
WORKER=aiops-m4-incident-worker-1
SECRETS=/srv/aiops/secrets
DEPLOY=/srv/aiops/m4/project/deploy/m4
D="sudo -n docker"
FAILS=0

ok()   { echo "  OK   $*"; }
ko()   { echo "  ECHEC $*"; FAILS=$((FAILS + 1)); }
step() { printf '\n== %s (%s)\n' "$1" "$(date -u +%H:%M:%S)"; }

reconnect() {
    for c in "$API" "$WORKER"; do
        if ! $D inspect -f '{{json .NetworkSettings.Networks}}' "$c" | grep -q "\"$NET\""; then
            $D network connect "$NET" "$c" && echo "  (reconnecte : $c)"
        fi
    done
}
trap reconnect EXIT INT TERM

code()  { curl -s -o /dev/null -m 10 -w '%{http_code}' "http://127.0.0.1:8000$1"; }
# Jeton par l'entree standard (-K -) : jamais visible dans la liste des processus.
rcode() { printf 'header = "Authorization: Bearer %s"\n' "$(cat "$SECRETS/aiops_read_token")" \
            | curl -s -o /dev/null -m 10 -w '%{http_code}' -K - "http://127.0.0.1:8000$1"; }
wait_code() {  # $1 = route, $2 = code attendu, $3 = delai max (s)
    local c=""
    for _ in $(seq 1 "$3"); do c=$(code "$1"); [ "$c" = "$2" ] && { echo "$c"; return 0; }; sleep 1; done
    echo "$c"; return 1
}
wlogs() { $D logs --since "$1" "$WORKER" 2>&1; }

for c in "$API" "$WORKER"; do
    $D inspect "$c" >/dev/null 2>&1 || { echo "conteneur absent : $c"; exit 1; }
done

step "0. etat de reference"
[ "$(code /ready)" = 200 ] && ok "/ready 200" || ko "/ready pas 200 au depart"
[ "$(rcode '/api/v1/incidents?limit=1')" = 200 ] && ok "lecture avec jeton 200" || ko "lecture avec jeton"

step "1. base injoignable pour l'API (lien reseau coupe 20 s)"
$D network disconnect "$NET" "$API"
c=$(wait_code /ready 503 20) && ok "/ready -> $c (jamais 200 sans base)" || ko "/ready -> $c au lieu de 503"
c=$(rcode '/api/v1/incidents?limit=1'); [ "$c" = 503 ] && ok "lecture -> 503 (jamais une liste vide)" || ko "lecture -> $c au lieu de 503"
c=$(code /health); [ "$c" = 200 ] && ok "/health -> 200 (le processus vit)" || ko "/health -> $c"
sleep 10
$D network connect "$NET" "$API"
c=$(wait_code /ready 200 30) && ok "retour : /ready -> $c" || ko "pas de retour a 200 apres reconnexion ($c)"
c=$(rcode '/api/v1/incidents?limit=1'); [ "$c" = 200 ] && ok "retour : lecture -> 200" || ko "retour : lecture -> $c"

step "2. base injoignable pour le worker (lien reseau coupe 150 s)"
t0=$(date -u +%Y-%m-%dT%H:%M:%SZ)
$D network disconnect "$NET" "$WORKER"
sleep 150
$D network connect "$NET" "$WORKER"
wlogs "$t0" | grep -q "worker iteration failed" && ok "echec signale dans les journaux (rien ecrit, ROLLBACK)" \
    || ko "aucun 'worker iteration failed' pendant la coupure"
$D inspect -f '{{.State.Running}} {{.RestartCount}}' "$WORKER" | grep -q '^true 0$' \
    && ok "le worker n'a pas plante (en marche, 0 redemarrage)" || ko "etat du worker : $($D inspect -f '{{.State.Status}} restarts={{.RestartCount}}' "$WORKER")"
t1=$(date -u +%Y-%m-%dT%H:%M:%SZ)
sleep 75
wlogs "$t1" | grep -qE "window=[0-9]{4}-" && ok "reprise : fenetres traitees apres reconnexion" || ko "pas de reprise visible"
echo "  --- journaux du worker pendant la coupure (extrait)"
wlogs "$t0" | grep -E "iteration failed|window=|restored|standby" | grep -v '^\s*File' | tail -n 6 | sed 's/^/    /'

step "3. redemarrage du worker"
TS='[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}\+00:00'
before=$(wlogs 10m | grep -oE "window=$TS" | tail -n 1 | cut -d= -f2)
t2=$(date -u +%Y-%m-%dT%H:%M:%SZ)
( cd "$DEPLOY" && $D compose --env-file .env -f compose.yml restart incident-worker >/dev/null )
sleep 75
restored=$(wlogs "$t2" | grep -oE "restored cursor=$TS" | head -n 1 | cut -d= -f2)
echo "  derniere minute traitee avant arret : ${before:-aucune} | curseur relu au demarrage : ${restored:-aucun}"
if [ -z "$restored" ]; then
    ko "pas de curseur relu au redemarrage"
elif [ -z "$before" ] || [[ "$restored" > "$before" ]] || [ "$restored" = "$before" ]; then
    # meme format date : l'ordre des textes = l'ordre des dates
    ok "reprise la ou il s'etait arrete (jamais avant : aucune minute rejouee)"
else
    ko "curseur relu ($restored) AVANT la derniere minute traitee ($before)"
fi
wlogs "$t2" | grep -qE "window=$TS" && ok "le worker continue apres redemarrage" || ko "aucune fenetre apres redemarrage"

step "4. aucun secret dans les journaux de production"
pw=$(python3 -c 'import sys, urllib.parse as u; print(u.unquote(u.urlsplit(sys.stdin.read().strip()).password or ""))' \
        < "$SECRETS/aiops_api_database_url")
leaks=0
for c in "$API" "$WORKER" aiops-m4-alertmanager-1 aiops-m4-grafana-1; do
    logs=$($D logs "$c" 2>&1)
    for s in "$pw" "$(cat "$SECRETS/aiops_read_token")" "$(cat "$SECRETS/aiops_webhook_token")"; do
        [ -n "$s" ] && printf '%s' "$logs" | grep -qF -- "$s" && { echo "  FUITE dans $c"; leaks=$((leaks + 1)); }
    done
done
unset pw logs
[ "$leaks" = 0 ] && ok "mot de passe API et jetons absents des journaux des 4 services M4" || ko "$leaks fuite(s)"

step "bilan"
[ "$(code /ready)" = 200 ] && ok "etat final : /ready 200" || ko "etat final : /ready pas 200"
if [ "$FAILS" = 0 ]; then echo "SCENARIOS M4 : TOUS OK"; else echo "SCENARIOS M4 : $FAILS ECHEC(S)"; exit 1; fi
