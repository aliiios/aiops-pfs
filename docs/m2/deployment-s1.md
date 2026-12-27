# M2 — CloudLab S1 deployment

## Topology and prerequisites

- S1/node0 (10.10.1.1): central PostgreSQL and ETL; M1 monitoring and M4 services.
- S2/node1 (10.10.1.2): ML inference and training.
- S3/node2 (10.10.1.3): experimental lab application.
- SSD mounted at /srv/aiops; Docker data root on SSD.
- Existing M1 network `aiops-s1_default`, Prometheus at `http://prometheus:9090`.
- Project directory: `/srv/aiops/m2/project`; Compose project: `aiops-m2-s1`; persistent volume: `aiops-m2-s1_postgres_data`.
- Secrets: `/srv/aiops/m2/secrets`; backups: `/srv/aiops/m2/backups`.

## Initial deployment (do not expose an unconfigured database)

1. Copy the tracked deployment files into the project directory. Create a protected `.env.m2.s1` from `.env.m2.s1.example` with unique generated credentials (mode 600).
2. For a fresh install, temporarily remove the PostgreSQL ports mapping from a local copy of the Compose configuration. Start PostgreSQL and validate its volume and health.
3. Apply migrations 001–005 in order, then `data/catalog/seed_targets.sql`. Do not rerun migrations blindly on an existing database.
4. Create individual LOGIN roles `aiops_ingest_svc`, `aiops_ml_svc`, `aiops_api_svc`, `aiops_grafana_svc`, each inheriting only its corresponding NOLOGIN role. Use separate generated passwords; no passwords in Git or command history.
5. Generate an internal CA and server certificate with SAN IP:10.10.1.1 and DNS:postgres. Protect private keys with mode 600. Install the server key and certificate in PGDATA, owned by postgres. Set ssl_cert_file, ssl_key_file and ssl=on, reload configuration and verify SHOW ssl.
6. Back up the current pg_hba.conf. Review the tracked template `data/deploy/s1/pg_hba.conf`; verify the actual Docker data-network subnet before installing it. Check pg_hba_file_rules for errors, reload, and test existing service connections.
7. Coordinate with M1 before installing the firewall: the systemd service is required by Docker, so failure can affect all Docker services. Install the tracked script as /usr/local/sbin/aiops-m2-pg-firewall.sh (root-owned, mode 750), the unit as /etc/systemd/system/aiops-m2-pg-firewall.service (root-owned, mode 644). Verify the private interface name, then run systemctl daemon-reload and enable --now aiops-m2-pg-firewall.service. Check active status, raw PREROUTING and DOCKER-USER rules. Do not restart Docker just to test this.
8. Only after TLS, HBA and firewall checks pass, enable the tracked private PostgreSQL mapping (10.10.1.1:5432:5432). Coordinate brief database downtime with the team. Never remove its volume.

The current HBA template preserves local trust rules; these are not suitable as evidence of password authentication. Test through a separate container or S2. Shared CloudLab OS accounts are not an isolation boundary between team members. Firewall persistence after reboot still requires a coordinated test.

## Operations

From the project directory:

```bash
dc() {
  sudo docker compose --env-file .env.m2.s1 -f data/compose.s1.yml "$@"
}
dc config --quiet
dc up -d --no-deps --wait --wait-timeout 60 postgres
dc --profile etl up -d --build etl
dc ps
dc logs --tail 30 etl
dc exec postgres psql -U aiops_admin -d aiops -c "SELECT * FROM public.cursors;"
dc exec postgres psql -U aiops_admin -d aiops -c "SELECT COUNT(*) FROM public.features;"
```

Use `dc --profile etl restart etl` for routine ETL restart. Never run down -v against production. Before database recreation or schema changes, create a protected pg_dump -Fc backup and check its archive listing with pg_restore -l. A database dump alone does not back up cluster roles, TLS private keys or firewall configuration. Full recovery and RPO/RTO measurement are tracked in #14.

## Integration

ETL joins both M1 monitoring network and `aiops-m2-s1_data_network` (observed subnet 172.20.0.0/16). M4 API, worker and Grafana must join the data network in addition to monitoring, use postgres:5432 and their respective service accounts. No extra host port is required for M4.

M3 uses private endpoint 10.10.1.1:5432 and account aiops_ml_svc. The CA certificate and pgpass were provisioned on S2 in /home/rssp/.config/aiops/ml-db/ (pgpass mode 600). Never copy CA or server private keys to S2.

Native client DSN (no embedded password):

```text
postgresql://aiops_ml_svc@10.10.1.1:5432/aiops?sslmode=verify-full&sslrootcert=/home/rssp/.config/aiops/ml-db/ca.crt&passfile=/home/rssp/.config/aiops/ml-db/pgpass
```

Docker clients must mount the CA and pgpass read-only, use container paths and verify the actual source address and TLS. Validate M3's actual deployment separately.

ETL: 60-second UTC windows, 15-second grace, scheduled at +18 s; bounded bootstrap and batch size 60. ML +30 s and worker +40 s are planned offsets, not completion barriers. Features and watermark commit atomically.

The ETL process also serves `/health` and `/metrics` on container port 9108.
Compose exposes this port to the service's data and existing monitoring
networks only; it does not publish a host port. Its healthcheck calls
`http://127.0.0.1:9108/health`, which is 200 only when the latest cycle and
cursor are fresh and both dependencies were reachable. The default stale
threshold is 120 seconds. M1 must add `etl:9108` to its existing Prometheus
scrape configuration and verify the target from the monitoring network before
dashboards or alerts rely on these metrics. No shared monitoring config is
changed by this PR.

After a coordinated deployment, these commands read the endpoints from inside
the ETL container:

```sh
dc --profile etl exec -T etl python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:9108/health', timeout=3).read().decode())"
dc --profile etl exec -T etl python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:9108/metrics', timeout=3).read().decode())"
```

They are read-only. Diagnose failed health responses from the dependency
checks and structured journal events; do not restart PostgreSQL or Prometheus
as a diagnostic action.

## Validation evidence (CloudLab, 2026-12-20)

- 71 ETL tests passed locally; initial ingestion 240 valid rows over 60 windows.
- Migrations 001–005, four targets, service-role permissions verified.
- M4 API and Grafana database connections tested from independent Docker clients.
- PostgreSQL published only on 10.10.1.1:5432. S2 TCP test successful; S3 TCP test did not connect.
- M3 TLS verify-full, SQL read/write privileges, denial of plaintext tested from a temporary S2 client.
- PostgreSQL recreated with persistent volume: feature count 540 then 544; watermark advanced from 20:00 to 20:01 UTC, with +18 s commits.

## Remaining work

- Confirm firewall persistence after coordinated reboot; verify certificate renewal and recovery procedure.
- Test real M3 and M4 containers and end-to-end ETL → ML → incident worker → Grafana, including late results.
- ETL health/metrics scrape configuration and end-to-end deployment validation (#15); M1 must add/verify the scrape job.
- Versioned ground-truth dataset (#13); full retention, backups and restore (#14); final report (#16).


## Deterministic Docker data network

The M2 Compose data network uses explicit IPAM configuration:

- Network: aiops-m2-s1_data_network
- Subnet: 172.20.0.0/16
- Gateway: 172.20.0.1

This subnet must match the Docker-network entry in
data/deploy/s1/pg_hba.conf.

Before initial deployment or network recreation, inspect the existing
Docker networks and host routes to detect overlapping subnets.

    sudo docker network inspect aiops-m2-s1_data_network \
      --format '{{json .IPAM.Config}}'

    sudo docker network inspect \
      $(sudo docker network ls -q) \
      --format '{{.Name}} {{json .IPAM.Config}}'

    ip -4 route

If an overlap exists, coordinate a new subnet with M1 and M4
and update both Compose IPAM and the PostgreSQL HBA configuration.

The currently deployed network already uses the intended subnet.

Do not recreate an active network merely to apply the explicit IPAM
declaration. Network recreation requires a coordinated maintenance
window because M2 and M4 services depend on it.

Never delete the PostgreSQL production volume.

## Emergency firewall recovery

The firewall unit is intentionally required by Docker to protect
the PostgreSQL private endpoint before containers start.

This recovery procedure applies when Docker has failed to start
because the firewall unit failed.

Do not execute this procedure as a routine deployment step.

### 1. Diagnose the failure

Coordinate with M1 and notify M3/M4.

Use a trusted administrator session or the CloudLab console.

    sudo systemctl status aiops-m2-pg-firewall.service --no-pager
    sudo systemctl status docker.service --no-pager

    sudo journalctl \
      -u aiops-m2-pg-firewall.service \
      -u docker.service \
      -b --no-pager -n 100

    sudo systemctl cat aiops-m2-pg-firewall.service

    sudo bash -n /usr/local/sbin/aiops-m2-pg-firewall.sh

    ip -br addr

    sudo iptables -w -t raw -S PREROUTING

Confirm that the private PostgreSQL endpoint is still 10.10.1.1:5432.

Identify the underlying failure before attempting recovery.

### 2. Protect PostgreSQL during recovery

If Docker is stopped and recovery is required, install a temporary
fail-closed rule that blocks incoming traffic to the published
PostgreSQL endpoint before Docker NAT.

This deliberately interrupts remote M3 database connectivity until
the normal firewall policy is restored.

    sudo iptables -w -t raw -C PREROUTING \
      -p tcp -d 10.10.1.1/32 --dport 5432 \
      -m comment --comment aiops-m2-emergency-5432 \
      -j DROP \
    || sudo iptables -w -t raw -I PREROUTING 1 \
      -p tcp -d 10.10.1.1/32 --dport 5432 \
      -m comment --comment aiops-m2-emergency-5432 \
      -j DROP

Verify that the temporary rule exists:

    sudo iptables -w -t raw -C PREROUTING \
      -p tcp -d 10.10.1.1/32 --dport 5432 \
      -m comment --comment aiops-m2-emergency-5432 \
      -j DROP

If this rule cannot be installed and verified, do not bypass the
firewall dependency or start Docker with PostgreSQL exposed.

Escalate the failure to M1.

### 3. Restore the normal firewall unit

Recover the known-good firewall script and unit from the reviewed
deployment files.

    cd /srv/aiops/m2/project

    sudo install -o root -g root -m 750 \
      data/deploy/s1/aiops-m2-pg-firewall.sh \
      /usr/local/sbin/aiops-m2-pg-firewall.sh

    sudo install -o root -g root -m 644 \
      data/deploy/s1/aiops-m2-pg-firewall.service \
      /etc/systemd/system/aiops-m2-pg-firewall.service

    sudo bash -n \
      /usr/local/sbin/aiops-m2-pg-firewall.sh

    sudo systemctl daemon-reload

    sudo systemctl reset-failed \
      aiops-m2-pg-firewall.service docker.service

Ensure that the firewall is enabled:

    sudo systemctl enable aiops-m2-pg-firewall.service

Start and verify the normal firewall:

    sudo systemctl start aiops-m2-pg-firewall.service

    sudo systemctl is-active aiops-m2-pg-firewall.service

    sudo iptables -w -t raw -S PREROUTING

    sudo iptables -w -S DOCKER-USER

Confirm that the normal source-IP and private-interface restrictions
are present.

If the normal firewall still fails, retain the temporary protection
and do not bypass the dependency. Coordinate infrastructure recovery
with M1.

### 4. Recover Docker and PostgreSQL

Only after the firewall starts successfully:

    sudo systemctl start docker.service

    sudo systemctl is-active docker.service

    sudo docker ps

    sudo iptables -w -C FORWARD -j DOCKER-USER

Verify that Docker is healthy and that the normal firewall rules have
not disappeared.

Keep the temporary emergency rule in place until the normal firewall
policy, PostgreSQL TLS and HBA configuration have been verified.

From the M2 Compose project directory:

    dc ps

    dc exec postgres \
      psql -U aiops_admin -d aiops \
      -c "SHOW ssl;"

    dc exec postgres \
      psql -U aiops_admin -d aiops \
      -c "SELECT * FROM pg_hba_file_rules WHERE error IS NOT NULL;"

Expected: SSL is enabled and no HBA parsing errors are returned.

### 5. Restore normal remote access

Only after the normal firewall rules and PostgreSQL access policy
have been verified, remove the temporary emergency rule:

    sudo iptables -w -t raw -D PREROUTING \
      -p tcp -d 10.10.1.1/32 --dport 5432 \
      -m comment --comment aiops-m2-emergency-5432 \
      -j DROP

Do not flush iptables chains.

Do not disable Docker firewall management.

Do not publish PostgreSQL on a public interface.

Verify:

- Prometheus readiness and M1 monitoring targets.
- PostgreSQL container health.
- ETL logs and advancing watermark.
- Successful private TCP and TLS-authenticated connection from S2.
- Rejection of unauthorized S3 PostgreSQL access.
- M4 database connectivity through the Docker data network.

### 6. Recovery evidence

Record:

- Failure timestamp and root cause.
- Firewall service recovery time.
- Docker recovery time.
- PostgreSQL readiness time.
- ETL watermark recovery.
- M1, M3 and M4 connectivity verification.

A real reboot or failure simulation must be coordinated with the team.

Do not deliberately interrupt the production Docker daemon merely
to validate this procedure.


Do not commit .env files, pgpass, passwords, private keys or database dumps.

## ETL observability rollout

The [27 December audit](etl-operational-audit-20261227.md) confirms revision `0c8917a`, port 9108 internal and the `etl` alias on `aiops-s1_default`. M1 owns the shared scrape.
