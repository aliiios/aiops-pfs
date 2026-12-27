#!/usr/bin/env bash
# Integration M4 <-> Prometheus de M1 sur node0, avec retour arriere SUR.
#
#   m1-integration.sh install    sauvegarde les fichiers de M1 + copie les regles M4 (alerts/)
#                                et note EXACTEMENT les fichiers copies (preuve de propriete M4)
#   (modifier a la main prometheus.yml et compose.s1.yml : deploy/m4/README.md section 3)
#   m1-integration.sh apply      verifie (promtool), note l'etat "apres M4", redemarre Prometheus
#   m1-integration.sh rollback   restaure M1 et retire UNIQUEMENT les fichiers copies par M4
#   m1-integration.sh status     affiche l'etat (lecture seule)
#
# Regles de securite : arret a la premiere erreur ; rien n'est supprime ni restaure si une
# empreinte ne correspond pas ; un dossier alerts/ qui existait avant M4 n'est jamais touche ;
# les modifications faites par M1 apres le deploiement ne sont jamais ecrasees ; un seul
# lancement a la fois (flock, libere par le noyau meme si le processus est tue).
set -euo pipefail
umask 077

AIOPS_ROOT="${AIOPS_ROOT:-/srv/aiops}"
M1_DIR="${M1_DIR:-$AIOPS_ROOT/project}"
KIT_DIR="${KIT_DIR:-$AIOPS_ROOT/m4/project}"
STATE="${STATE_DIR:-$AIOPS_ROOT/backup/m4-integration}"
PROM_CONTAINER="${PROM_CONTAINER:-aiops-s1-prometheus-1}"
PROM_URL="${PROM_URL:-http://127.0.0.1:9090}"
read -r -a DOCKER <<< "${DOCKER:-sudo docker}"
CURL="${CURL:-curl}"
M1_FILES=(monitoring/prometheus/prometheus.yml infra/compose.s1.yml)

die() { echo "ARRET : $*" >&2; exit 1; }
info() { echo "-- $*"; }

lock() {
    mkdir -p "$(dirname "$STATE")"
    exec 9>"$(dirname "$STATE")/.m4-integration.lock"
    flock -n 9 || die "une autre integration/retour arriere est en cours"
}

prom_compose() {
    # Le projet compose EXACT du Prometheus qui tourne (labels du conteneur) : jamais un 2e Prometheus.
    local project workdir files
    project=$("${DOCKER[@]}" inspect "$PROM_CONTAINER" --format '{{index .Config.Labels "com.docker.compose.project"}}')
    workdir=$("${DOCKER[@]}" inspect "$PROM_CONTAINER" --format '{{index .Config.Labels "com.docker.compose.project.working_dir"}}')
    files=$("${DOCKER[@]}" inspect "$PROM_CONTAINER" --format '{{index .Config.Labels "com.docker.compose.project.config_files"}}')
    [ -n "$project" ] && [ -n "$files" ] || die "projet compose de $PROM_CONTAINER introuvable"
    "${DOCKER[@]}" compose -p "$project" --project-directory "$workdir" -f "$files" "$@"
}

promtool_check() {
    local image
    image=$("${DOCKER[@]}" inspect "$PROM_CONTAINER" --format '{{.Config.Image}}')
    local mounts=(-v "$M1_DIR/monitoring/prometheus:/etc/prometheus:ro")
    [ -d "$M1_DIR/alerts" ] && mounts+=(-v "$M1_DIR/alerts:/etc/aiops-alerts:ro")
    "${DOCKER[@]}" run --rm "${mounts[@]}" --entrypoint promtool "$image" \
        check config /etc/prometheus/prometheus.yml || die "promtool refuse la configuration"
}

wait_ready() {
    for _ in $(seq 1 "${READY_TRIES:-30}"); do
        "$CURL" -fsS "$PROM_URL/-/ready" >/dev/null 2>&1 && return 0
        sleep "${READY_SLEEP:-2}"
    done
    die "Prometheus ne repond pas sur $PROM_URL/-/ready"
}

rules_contain_aiops() {
    # 0 = regles AIOps chargees, 1 = absentes ; une erreur de lecture ARRETE (jamais "absent" par defaut).
    local body
    body=$("$CURL" -fsS "$PROM_URL/api/v1/rules") || die "lecture des regles Prometheus impossible"
    grep -q '"AIOps' <<<"$body"
}

cmd_install() {
    lock
    [ -d "$M1_DIR/monitoring/prometheus" ] && [ -f "$M1_DIR/infra/compose.s1.yml" ] || die "copie de M1 introuvable dans $M1_DIR"
    [ -d "$KIT_DIR/alerts/rules" ] || die "kit M4 introuvable dans $KIT_DIR (section 1 bis)"
    [ ! -e "$STATE" ] || die "une integration existe deja ($STATE) : faire d'abord le retour arriere"
    [ ! -e "$M1_DIR/alerts" ] || die "$M1_DIR/alerts existe deja (pas a M4) : a voir avec M1, rien n'a ete modifie"

    mkdir -p "$STATE"
    (cd "$M1_DIR" && sha256sum "${M1_FILES[@]}") > "$STATE/m1-before.sha256"
    cp -p "$M1_DIR/monitoring/prometheus/prometheus.yml" "$STATE/prometheus.yml.before"
    cp -p "$M1_DIR/infra/compose.s1.yml" "$STATE/compose.s1.yml.before"

    cp -R "$KIT_DIR/alerts" "$M1_DIR/alerts"
    # umask 077 protege les sauvegardes, mais Prometheus (utilisateur nobody) doit LIRE les regles.
    chmod -R u=rwX,go=rX "$M1_DIR/alerts"
    (cd "$M1_DIR" && find alerts -type f -print0 | sort -z | xargs -0 sha256sum) > "$STATE/alerts-created-by-m4.sha256"
    date -u +%Y-%m-%dT%H:%M:%SZ > "$STATE/installed_at"
    info "sauvegarde + regles copiees ($(wc -l < "$STATE/alerts-created-by-m4.sha256") fichiers notes dans $STATE)"
    info "suite : modifier prometheus.yml et compose.s1.yml (README section 3), puis : $0 apply"
}

cmd_apply() {
    lock
    [ -f "$STATE/m1-before.sha256" ] || die "lancer d'abord : $0 install"
    if (cd "$M1_DIR" && sha256sum --quiet -c "$STATE/m1-before.sha256" >/dev/null 2>&1); then
        die "prometheus.yml et compose.s1.yml n'ont pas ete modifies (README section 3)"
    fi
    promtool_check
    (cd "$M1_DIR" && sha256sum "${M1_FILES[@]}") > "$STATE/m1-after.sha256"
    prom_compose up -d prometheus
    wait_ready
    rules_contain_aiops || die "Prometheus est pret mais les regles AIOps ne sont pas chargees"
    info "Prometheus redemarre avec les regles M4"
}

cmd_rollback() {
    lock
    if [ ! -e "$STATE" ]; then info "aucune integration M4 a retirer : rien a faire"; return 0; fi
    for f in m1-before.sha256 alerts-created-by-m4.sha256 prometheus.yml.before compose.s1.yml.before; do
        [ -f "$STATE/$f" ] || die "etat incomplet : $STATE/$f manquant"
    done
    cd "$M1_DIR"

    # ---- Phase 1 : TOUT verifier, sans rien modifier --------------------------------
    if [ -n "$("${DOCKER[@]}" ps -q --filter label=com.docker.compose.project=aiops-m4)" ]; then
        die "des services M4 tournent encore : d'abord 'docker compose -f compose.yml down' (README section 7)"
    fi
    local restore=1
    if sha256sum --quiet -c "$STATE/m1-before.sha256" >/dev/null 2>&1; then
        restore=0
        info "fichiers de M1 deja dans l'etat d'avant M4"
    else
        [ -f "$STATE/m1-after.sha256" ] || die "fichiers de M1 modifies mais 'apply' n'a jamais ete enregistre : comparer a la main avec $STATE"
        sha256sum --quiet -c "$STATE/m1-after.sha256" >/dev/null 2>&1 \
            || die "prometheus.yml ou compose.s1.yml a change APRES le deploiement M4 : rien n'est ecrase, fusion manuelle avec M1"
        local path backup expected actual
        for path in "${M1_FILES[@]}"; do
            backup="$STATE/$(basename "$path").before"
            expected=$(awk -v p="$path" '{ f = $0; sub(/^[0-9a-f]+  /, "", f); if (f == p) print $1 }' "$STATE/m1-before.sha256")
            actual=$(sha256sum "$backup" | cut -d' ' -f1)
            [ -n "$expected" ] && [ "$actual" = "$expected" ] || die "sauvegarde alteree ($backup) : rien n'est restaure"
        done
    fi
    sha256sum --quiet --ignore-missing -c "$STATE/alerts-created-by-m4.sha256" \
        || die "un fichier de regles M4 a ete modifie : rien n'est modifie, a voir a la main"

    # ---- Phase 2 : agir ---------------------------------------------------------------
    if [ "$restore" = 1 ]; then
        cp -p "$STATE/prometheus.yml.before" monitoring/prometheus/prometheus.yml
        cp -p "$STATE/compose.s1.yml.before" infra/compose.s1.yml
        sha256sum -c "$STATE/m1-before.sha256" || die "la restauration ne correspond pas a la sauvegarde"
    fi
    # Prometheus sur la configuration restauree (qui ne monte plus alerts/), puis sante.
    promtool_check
    prom_compose up -d prometheus
    wait_ready
    if rules_contain_aiops; then die "des regles AIOps sont encore chargees apres redemarrage"; fi

    # Seulement maintenant : retirer NOS fichiers, puis les dossiers devenus vides.
    local line
    while IFS= read -r line; do
        rm -f -- "${line#*  }"
    done < "$STATE/alerts-created-by-m4.sha256"
    if [ -d alerts ]; then find alerts -depth -type d -empty -delete; fi
    if [ -e alerts ]; then
        info "alerts/ conserve : il contient des fichiers qui ne sont pas a M4 :"
        find alerts -type f
    fi

    mv "$STATE" "$STATE.rolled-back-$(date -u +%Y%m%dT%H%M%SZ)"
    info "retour arriere termine : M1 restaure et sain, regles M4 retirees"
}

cmd_status() {
    [ -e "$STATE" ] || { echo "aucune integration M4 active"; return 0; }
    echo "integration M4 installee le $(cat "$STATE/installed_at" 2>/dev/null || echo '?')"
    [ -f "$STATE/m1-after.sha256" ] && echo "apply : fait" || echo "apply : pas encore"
    (cd "$M1_DIR" && sha256sum --quiet -c "$STATE/m1-before.sha256" >/dev/null 2>&1) \
        && echo "fichiers M1 : etat d'avant M4" || echo "fichiers M1 : modifies"
}

case "${1:-}" in
    install) cmd_install ;;
    apply) cmd_apply ;;
    rollback) cmd_rollback ;;
    status) cmd_status ;;
    *) echo "usage : $0 install|apply|rollback|status" >&2; exit 2 ;;
esac
