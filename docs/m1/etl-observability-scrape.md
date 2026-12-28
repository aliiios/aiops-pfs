# ETL Prometheus scrape

## Target

Prometheus scrapes `etl:9108/metrics` from its existing Compose network. The
endpoint is provided by the M2 ETL service on node0. The job labels the series
with target `s1.etl`, host `s1`, and service `etl`. Existing scrape jobs and
rule files remain in place.

## Read-only check

A GET from `aiops-s1-prometheus-1` to `http://etl:9108/metrics` returned HTTP
200. The response contained ETL success/error counters, Prometheus and
PostgreSQL dependency status, cursor freshness, ingestion lag and stale
status. At the check, cycle errors were zero and stale was zero. This confirms
endpoint reachability, not that the new Prometheus scrape job is active.

The candidate `monitoring/prometheus/prometheus.yml` passed
`promtool check config` with the deployment layout: `host.yml` (7 recording
rules), `lab.yml` (5 recording rules) and the canonical M4 `incidents.yml`
(3 alert rules). Ansible stages the M4 source from
`alerts/rules/incidents.yml` alongside the existing host/lab files; the
configuration's `/etc/prometheus/rules/*.yml` glob must discover all three.
No production deployment or reload was performed to validate this PR.

## Deployment after approval

Follow the pre-deployment checks in
[prometheus-alerting.md](prometheus-alerting.md), including M4 readiness,
current incidents, configuration drift, mounts and rollback readiness.

**Deployment prerequisite:** the helper at main `d11600d` still expects the
11-target M4 layout; adding ETL makes 12. Its exact-inventory check will reject
that layout and attempt rollback. The ETL-aware activation/restore checks
are prepared in [PR #88](https://github.com/aliiios/aiops-pfs/pull/88).
Integrate reviewed helper support and validate the resulting rule/target
inventory before requesting rollout. If that change adds a rule file, update
the validation inventory accordingly; the three-file counts above describe
this PR's current candidate. Do not run the command below against the
unadapted helper or bypass its checks.

After separate deployment approval, the existing playbook stages a private
candidate on the SSD and runs promtool with the cached Prometheus image and
networking disabled. It validates the resolved Compose mounts and all rule
files before changing live files. It then saves and validates a checksum-backed
`snapshot-...` baseline. Keep the printed snapshot ID.

For an existing deployment, the helper replaces files atomically **inside the
existing configuration directory**, validates the installed candidate again,
and sends SIGHUP to the existing Prometheus container. It does not normally
recreate that container. The named TSDB volume `aiops-s1_prometheus_data` stays
mounted. Require the same container ID/start time and volume after reload,
`prometheus_config_last_reload_successful == 1`, a strictly newer
`prometheus_config_last_reload_success_timestamp_seconds`, readiness and fresh
successful scrapes. From the reviewed repository root, only after approval:

```sh
ANSIBLE_LOCAL_TEMP=/tmp/aiops-ansible-tmp \
  ansible-playbook -i infra/ansible/inventory.ini \
  infra/ansible/deploy-prometheus.yml --limit central
```

## Automatic rollback and explicit restore

If activation, reload or post-reload validation fails, the helper attempts to
restore the validated baseline and reload it, checking snapshot hashes,
installed configuration, readiness, rule health and fresh scrapes. Ansible
still reports the original failure; verify the restored state. If recovery
fails or the process is interrupted, preserve
`/srv/aiops/backup/prometheus/pending` and use its exact snapshot name.

For a separately approved explicit restore, replace the placeholder with an
existing snapshot basename under `/srv/aiops/backup/prometheus` on node0:

```sh
ANSIBLE_LOCAL_TEMP=/tmp/aiops-ansible-tmp \
  ansible-playbook -i infra/ansible/inventory.ini \
  infra/ansible/deploy-prometheus.yml --limit central \
  -e prometheus_restore=snapshot-EXAMPLE
```

Explicit restore also validates and reloads the snapshot when files already
match. A snapshot taken before this ETL scrape was activated should restore
the previous inventory without ETL. Preserve any M4 rules/Alertmanager
configuration present in that snapshot. Never delete the TSDB volume or bring
down the stack for configuration recovery.

## Post-reload ETL verification

After the approved reload, verify `/-/ready` returns 200 and inspect
`/api/v1/targets?state=active`. Require job `etl`, instance `etl:9108`, target
`s1.etl`, health `up`, empty `lastError` and `lastScrape` advancing after the
reload. The existing 11 targets remain present; the total becomes 12 for
this candidate. The API scrape, M4 rule health and Alertmanager destination
must remain valid as well.

Observe at least two 15-second scrape intervals. Query the following through
`/api/v1/query` (URL-encode each PromQL expression):

```promql
up{job="etl",target_id="s1.etl"}
timestamp(aiops_etl_cycles_total{job="etl",target_id="s1.etl"})
timestamp(aiops_etl_stale{job="etl",target_id="s1.etl"})
aiops_etl_stale{job="etl",target_id="s1.etl"}
aiops_etl_cursor_freshness_seconds{job="etl",target_id="s1.etl"}
aiops_etl_ingestion_lag_seconds{job="etl",target_id="s1.etl"}
```

Require `up=1` and actual sample timestamps newer than the reload and advancing
on the next observation; a previously cached result is insufficient. Zero
counters or unchanged counter values can be valid, so check freshness rather
than requiring every value to change. Inspect dependency gauges and stale/
cursor/lag values separately: exporter reachability alone does not establish
healthy ingestion, unknown `-1` values are not zero, and a single lag gauge
does not prove an ingestion-lag p95 objective. If target or fresh-metric
verification fails after rollout, use the retained baseline and documented
restore procedure rather than restarting or recreating Prometheus.
