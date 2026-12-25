#!/usr/bin/env bash

set -euo pipefail

PRIVATE_IF="enp6s0f0"
PG_IP="10.10.1.1"
PG_PORT="5432"
ML_IP="10.10.1.2/32"

ensure_rule() {
    local table="$1"
    local chain="$2"
    shift 2

    if ! iptables -w -t "$table" -C "$chain" "$@"; then
        iptables -w -t "$table" -I "$chain" 1 "$@"
    fi
}

# Protect the private PostgreSQL endpoint before Docker NAT.
ensure_rule raw PREROUTING \
    -p tcp -d "$PG_IP" --dport "$PG_PORT" \
    ! -s "$ML_IP" -j DROP

ensure_rule raw PREROUTING \
    ! -i "$PRIVATE_IF" \
    -p tcp -d "$PG_IP" --dport "$PG_PORT" \
    -j DROP

# Ensure the Docker filtering chain exists.
if ! iptables -w -S DOCKER-USER >/dev/null 2>&1; then
    iptables -w -N DOCKER-USER
fi

# Preserve the Docker forwarding restrictions.
ensure_rule filter DOCKER-USER \
    -p tcp ! -s "$ML_IP" \
    -m conntrack \
    --ctdir ORIGINAL \
    --ctorigdst "$PG_IP" \
    --ctorigdstport "$PG_PORT" \
    -j DROP

ensure_rule filter DOCKER-USER \
    ! -i "$PRIVATE_IF" -p tcp \
    -m conntrack \
    --ctdir ORIGINAL \
    --ctorigdst "$PG_IP" \
    --ctorigdstport "$PG_PORT" \
    -j DROP

echo "AIOps M2 PostgreSQL firewall rules installed"
