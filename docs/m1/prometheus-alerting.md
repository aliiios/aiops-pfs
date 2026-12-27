# S1 Prometheus alerting deployment and rollback

Use this procedure after deployment approval. Run Ansible from the repository root.
M1 owns the configuration reload. M4 owns `alerts/rules/incidents.yml`. Do not
combine this procedure with the M4 mount-based integration or rollback scripts.

## Layout and label contract

Ansible copies the canonical M4 file into the existing directory bind mount at
`/srv/aiops/project/monitoring/prometheus/rules/incidents.yml`. The existing
`/etc/prometheus/rules/*.yml` glob loads it alongside host and lab rules.
The TSDB stays on `aiops-s1_prometheus_data` at `/prometheus`.

The helper checks the resolved Compose volumes and the running container's
mounts. It requires one read-only directory bind at `/etc/prometheus` and
rejects single-file and nested mounts, including mounts over `rules/`.
Temporary files are created beside their destinations and renamed inside
the existing directory. Keep the directory itself in place. A single-file
mount could retain an old inode after replacement.

The trusted `aiops-api` job alone sets `honor_labels: true`. Its generated
`up` and the API's unlabeled `aiops_source_up` identify `s1.aiops-api`.
For incident samples the API supplies the affected `target_id`. The current
exporter leaves `job`, `instance` and `service_id` available to identify the
API. Review future exporter changes for collisions with any scrape labels.

## Before deployment

1. Confirm the central inventory targets node0 and the SSD is mounted at
   `/srv/aiops`. Ensure the Compose images are cached locally on S1. The
   playbook disables image pulls. Python 3 and Docker Compose are required.
2. Record Prometheus container ID, start time, volume, recent sample counts,
   targets, rule health and reload timestamp. Check for manual changes or a
   second copy of the M4 rules. Stop if disk and running state disagree.
3. From Prometheus check `aiops-api:8000/ready`, `aiops-api:8000/metrics` and
   `alertmanager:9093/-/ready` over HTTP. Check current incidents with M4.
   Existing incidents can immediately produce real notifications.
4. Avoid concurrent manual edits. The helper serializes M1 transactions only.

## Apply after approval

```sh
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/deploy-prometheus.yml --limit central
```

The playbook stages a private copy on the SSD, parses Compose and runs
`promtool check config` in a disposable container with networking disabled.
It requires discovery of host, lab and incident rules. An existing deployment
must match the Compose and Blackbox files, configured image, mount paths,
named volume and manual reload settings. Infrastructure changes require
separate review.

For an update, save the printed `snapshot-...` directory name. The helper
validates the backup before replacing changed files atomically one at a time.
It compares the installed manifest with the candidate and reruns
`promtool check config` against the installed directory before every SIGHUP.
Only the existing Prometheus container receives the signal.

The helper reads Prometheus's own `/metrics` endpoint immediately before
signalling. It requires `prometheus_config_last_reload_successful == 1`
and a strictly greater `prometheus_config_last_reload_success_timestamp_seconds`
in the same subsequent response. A previous success at the old timestamp
cannot pass. It waits for readiness and checks `/api/v1/rules` for all 12
healthy recording rules and exactly one `aiops-incidents` group containing
`AIOpsIncidentActive`, `AIOpsIncidentSourceDown` and `AIOpsApiDown`.
Each alert must have type `alerting`, health `ok` and no evaluation error.
An alert can be healthy while firing. Coordinate notification timing with M4.

The helper checks the 11 expected targets and the Alertmanager destination.
It then requires successful new scrapes
from previously healthy targets, an UP API target and an API source gauge
labeled `target_id="s1.aiops-api"`. A missing gauge or sustained scrape
failure triggers rollback. A reported `aiops_source_up=0` raises a warning
so the source outage alert remains active. Investigate this with M4.
An identical apply checks the gauges, rules, discovery and API scrape and
skips reload. Review the helper's expected targets and rule names whenever
the S1 inventory changes.

On a fresh host the playbook starts the S1 Compose services without forcing
recreation. S1 provides the Docker network that M4 needs. Initial startup
checks discovery and warns if API scraping is unavailable. Verify again
after M4 starts. There is no previous snapshot on first startup. If startup
fails, inspect the services and installed files before retrying. A
stopped or mismatched existing container requires operator review.

## Verify

- Confirm unchanged container ID, start time and TSDB volume on an update.
  Check `prometheus_config_last_reload_successful == 1` and the new timestamp.
- After several 15-second intervals, expect 11 healthy targets across six
  jobs, two successful Blackbox probes and all 12 recording rules healthy.
  Compare pre-existing series across the reload for missed samples.
- Check `up{job="aiops-api"} == 1`, `aiops_source_up == 1`, three healthy
  alerts in `aiops-incidents` and an active `alertmanager:9093` destination.
- With a naturally occurring incident, check that `aiops_incident_active`
  retains its affected target and `service_id="aiops-api"`. An empty result
  is expected without active incidents. Verify delivery separately with M4.

## Rollback

A failed update attempts to restore the previous files and reload them.
The helper writes the snapshot name to `/srv/aiops/backup/prometheus/pending`
before replacing files. If the process stops midway or rollback fails, the
next apply refuses to proceed and reports the required snapshot. Use the
restore command below with that name. Recovery verifies the snapshot
checksums and configuration, then reinstalls it directly without treating
partially replaced files as a valid baseline. Leave the marker in place
until the helper clears it after a verified reload and fresh scrape checks.
Automatic rollback and explicit restore both validate snapshot checksums,
run promtool, verify the installed files and require the same reload evidence
as an update. Explicit restore signals even when disk contents already match.

For a pre-M4 snapshot, expect the original ten targets and twelve healthy
recording rules, with no incident group, API target or active Alertmanager.
Fresh scrape checks omit the retired API target. For an integrated snapshot,
all three healthy alerts, API scrape, source metric and Alertmanager discovery
are required again. If recovery verification fails, preserve the pending
marker and investigate before retrying with its exact snapshot name.

Ansible still reports failure. Check the error and verify the restored state.
For a later rollback, use the exact saved snapshot basename under
`/srv/aiops/backup/prometheus/` on node0. Replace the example below.

```sh
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/deploy-prometheus.yml --limit central \
  -e prometheus_restore=snapshot-EXAMPLE
```

A normal restore validates the snapshot and backs up the current files. It restores
the previous incident rules or removes the deployed copy if absent from
the snapshot. Confirm the previous target and rule counts, Alertmanager
discovery, reload timestamp and continuous collection. The original baseline
had 10 targets, 12 recording rules and no Alertmanager.

If Prometheus is unreachable or validation blocks restore, inspect the saved snapshot
and current files, validate the snapshot with the same cached image, then
restore only the managed configuration and rule files from that snapshot.
Request SIGHUP only after validation and repeat the checks above. Never
delete the data volume or bring down the stack for configuration rollback.
Snapshots remain on the SSD for operator-managed retention.
