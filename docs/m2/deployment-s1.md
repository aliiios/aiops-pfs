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
- ETL health/metrics endpoints and automated deployment checks (#15).
- Versioned ground-truth dataset (#13); full retention, backups and restore (#14); final report (#16).

Do not commit .env files, pgpass, passwords, private keys or database dumps.
