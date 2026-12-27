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
`promtool check config`. Both existing rule files were loaded, with 7 host
rules and 5 lab rules. No production service was deployed, restarted or
reloaded during this check.

## Deployment after approval

The existing playbook copies Prometheus config and rules, validates them, then
recreates the Prometheus service when configuration changes. After approval,
from the repository root:

```sh
ANSIBLE_LOCAL_TEMP=/tmp/aiops-ansible-tmp \
  ansible-playbook -i infra/ansible/inventory.ini \
  infra/ansible/deploy-prometheus.yml --limit central
```

After the approved deployment, verify `/-/ready` and query
`/api/v1/targets?state=active` for the `etl` job and target `etl:9108`. Confirm
the target is `UP` and inspect `aiops_etl_cycles_total` and `aiops_etl_stale`.
