# Delegated M1 acceptance (issues #4 to #8), executed by M4

Baseline: main `34ef0fb`. Prepared 2027-01-01 (UTC) by M4 (Ilyas) for M1.
Implemented, tested offline, and validated live are reported separately.
**No live operation has been executed for this document.** Offline evidence:
[evidence/delegated-20270101](evidence/delegated-20270101/).

## 1. Status

| Issue | Already proven (reused) | Checked offline on 1 January | Still missing |
|---|---|---|---|
| #4 Monitoring | 12 UP targets ([timer inspection](../m1/healthy-host-timer-inspection-20261231.md)); three healthy host runs, one per node, with 59/59 valid windows and 236/236 samples for each of the seven canonical series, above the 95% target ([M2 report](../m2/bilan-independant-20270101.md)) | Full configuration passes promtool 3.17.0 | Fresh target snapshot; raw scrape coverage per target over those runs |
| #5 Rules | 19 recordings and 3 alerts observed healthy live; ETL lag p95 0 s over the same three periods | Rule tests pass, including counter reset and absent target | Fresh rule/ETL snapshot; comparison of deployed files with main |
| #6 Degradation | #115 and #131 reviewed and merged | 170 lab tests pass; `fault.py` hash identical in both releases | Digest check, staging, execution, recovery, M2 qualification |
| #7 Delivery | Publication, scan and registry digests ([28 December](../m1/continuous-delivery-issue7.md)) | 68 CD tests pass; planned sequence simulated | First managed deployment, N-1 rollback, live volume comparison |
| #8 Recovery | 30 s resource observation on three nodes; M2 isolated restore | Reviewed clone procedure rehearsed (section 5) | Clone run on node2; exporter restart and matched overhead stay limitations (section 6) |

## 2. Findings before any live step

1. **Some "read-only" steps can abort an M3 collection on node2.** The
   healthy-host guard polls every 15 s and rejects any process whose command line
   matches its conflict list. `release-lab.yml` runs `.../deploy_lab.py` (match
   `deploy.lab`) and `monitoring-clone.yml` runs
   `/srv/aiops/recovery-run-*/runner.py` (match `aiops.*recovery`), even for
   `clone-audit`, and both start before the shared lock is taken. Tasks 2, 3 and
   the #8 clone therefore all need the window on node2, including audits.
2. **The published schedule leaves no free slot.** Host validation runs 00:11 to
   12:00 UTC and the independent test starts at 12:11 UTC on 2 January. The gap is
   11 minutes; the sequence below needs about 75 minutes, or about 90 with the
   clone exercise of section 5. M3 proposed a provisional slot on 2 January, 08:30 to
   09:45 UTC (section 4.1). It fits the 75 minutes, **not** the clone exercise.
3. **APT, two timers.** Times recorded on node2 on 1 January
   ([evidence](../m1/evidence/network-pilot-guard-20270101/evidence.json)):
   - `apt-daily-upgrade`: next run 2 January 06:29 CST, **12:29 UTC**, after the slot.
   - `apt-daily`: next run 1 January 17:06 CST (23:06 UTC). With the standard Ubuntu
     schedule (06:00 and 18:00 local, up to 12 h random delay), the following run falls
     between **00:00 and 12:00 UTC on 2 January**. It can therefore hit the slot.

   Admission for the 600/600/600 profile refuses a launch if an APT job is due within
   2,280 s on any of the three nodes. The fresh `apt-daily` time on all three nodes is
   part of the M3 confirmation. `release-lab.yml` does not check APT itself.
4. **Use the 600 s fault for the M4 proof.** The ML worker is inactive, so each
   window waits up to 3 minutes. The third failed window is processed about 5 to 7
   minutes after the fault starts. With a 300 s fault the incident would open after
   service is already back.
5. **Order the releases as below.** Rollback consumes the retained slot. Deploying
   the opt-in image first would leave only the local `:dev` bootstrap image as
   fallback, which is not a verified N-1.
6. **Clone image.** `prom/prometheus:v3.17.0` was not cached on node2 on
   28 December. The playbook never pulls. M1 approved the pull on 2 January, inside
   the slot agreed with M3 only.

## 3. Releases

| Role | Actions run | Commit | Artifact | Opt-in |
|---|---|---|---|---|
| N-1 | [53177299195](https://github.com/aliiios/aiops-pfs/actions/runs/53177299195) | `47ba4bc` | `lab-release-53177299195-1` | off |
| N | [53177572886](https://github.com/aliiios/aiops-pfs/actions/runs/53177572886) | `34ef0fb` | `lab-release-53177572886-1` | on, for the experiment only |

Control hash of `lab/app/fault.py` (both commits):
`d84ec788381f294be4e75b033be16e9b618320edf383127af60b1d3c247661a2`.
The image digests are in each `release.json`; record them here after download.

## 4. Live sequence (one window covers #6 and #7)

### 4.1 Provisional slot: 2 January, 08:30 to 09:45 UTC

Proposed by M3, subject to the end of the validation collections and their recovery
checks. **Nothing starts without M3's explicit confirmation in writing.** Durations
are estimates.

| UTC | Action |
|---|---|
| 08:30 | M3 go; fresh checks: no unfinished run, no pending file, lock free, APT times |
| 08:35 | Step 1, N-1 |
| 08:41 | Step 2, N with opt-in |
| 08:47 | Step 3, staging |
| 08:50 | Step 4, launch. **Latest launch: 09:00** |
| 09:01 to 09:11 | HTTP 503 fault |
| 09:25 | Step 6, rollback, once the run is published and the `resolved` receipt stored |
| 09:35 | Final checks, then node2 handed back to M3 |
| 09:45 | End of slot |

- Not launched by 09:00: no experiment. What happens next depends on the **actual**
  deployment state, never on the clock alone: follow section 4.5.
- Go late or missing: start nothing and ask M3 for another slot.
- `resolved` receipt late: do not extend the slot for it. The receipt concerns
  node0 and can be collected afterwards. The rollback gate of section 4.5 still applies.

### 4.2 Commands

Preconditions: slot agreed in writing with M3, M1 informed, no unfinished run, no
pending file, lock free on node2. Stop at the first failure.

```sh
# Linux or WSL, clean checkout at the reviewed commit
git checkout 34ef0fb && git status --short
ap() { ansible-playbook -i infra/ansible/inventory.ini --private-key ~/.ssh/project1 \
  --ssh-common-args='-o IdentitiesOnly=yes -o StrictHostKeyChecking=yes -o UpdateHostKeys=no' "$@"; }
python3 deploy/cd/release.py validate ~/rel/n1/release.json   # commit must be 47ba4bc...
python3 deploy/cd/release.py validate ~/rel/n/release.json    # commit must be 34ef0fb...

# 1. N-1, capability off. Then wait 3 minutes for fresh series.
ap infra/ansible/release-lab.yml --limit node2 -e release_manifest=$HOME/rel/n1/release.json
# 2. N, capability on. Then wait 3 minutes.
ap infra/ansible/release-lab.yml --limit node2 -e release_manifest=$HOME/rel/n/release.json \
   -e release_allow_degradation=true
# 3. Stage the scenario files (no fault, no image change)
ap infra/ansible/deploy-application-degradation.yml -e application_degradation_stage=true
# 4. Launch. WINDOW_REF is the reference agreed with M3, never a placeholder.
ap infra/ansible/launch-application-degradation.yml -e application_degradation_launch=true \
   -e application_window_confirmed=true -e application_coordination_ref="$WINDOW_REF"
# 5. Follow on node2 (about 35 minutes)
#    journalctl -u aiops-app-experiment-UUID --utc --no-pager
# 6. Only if section 4.5 allows it: restore N-1, capability off
ap infra/ansible/release-lab.yml --limit node2 -e release_action=rollback
```

If a step fails:

- Release interrupted, or any doubt about the active version: read the state first and
  follow section 4.5. Traffic stays paused until the restored state is confirmed.
- Scenario interrupted: the gate expires by itself (620 s at most) and systemd runs
  the recovery. Do not roll back meanwhile. If its pending file remains, keep it and
  report to M1.
- Admission refused: do not retry in a loop; report the finding to M3.

### 4.3 Continuous traffic during the window

`aiops-traffic.service` is not held for the whole window. Each operation stops it,
then starts it again if it was active. The scenario also requires it to be running at
launch, so a full pause is not possible with the reviewed tools.

| Operation | Traffic before | During | After |
|---|---|---|---|
| Step 1, N-1 | Current cycle, **interrupted** | Stopped while the application is recreated and checked | New cycle A |
| Step 2, N with opt-in | Cycle A, **interrupted** | Stopped, same checks | New cycle B |
| Step 3, staging | Cycle B | Unchanged | Cycle B |
| Step 4, scenario | Cycle B, **interrupted** | Dedicated 2 req/s generator for the three phases | New cycle C |
| Step 6, rollback | Cycle C, **interrupted** | Stopped, same checks | New cycle D |

Consequences:

- Four cycles end as `failed_or_interrupted` (exit 143), which M2 imports as `aborted`.
  This is intentional and is not an application fault.
- Each restart creates a new run UUID and starts the load ramp again. Each recreation
  resets the application counters and can leave partial or missing minutes.
- Traffic resumes only after the new state is checked and saved. If that fails, it
  stays stopped and the operation stays pending (see "If a step fails").
- A cycle renews itself about every hour, with a 5 s gap. An operation started in that
  gap is refused without any change; check the state and run it once more.

**Exclusion from scientific qualification.** M4 asks M2 and M3 to exclude, for
`s3.lab-api`, everything from the first traffic stop of step 1 to 120 s after cycle D
starts. That covers the interrupted part of the current cycle and cycles A, B and C.
Inside that interval, only the scenario run itself can be qualified, by its own phases.
M3 decides whether `s3.host` windows are excluded too. No run is relabelled or edited.

**State after the window.** Rollback leaves the verified N-1 release with the opt-in
off, not the original local `aiops-lab-api:dev` image, which the helper no longer
retains at that point. From cycle D on, healthy data comes from that release; M2 and M3
decide whether it is comparable with earlier healthy runs.

Traffic ledger, filled from `journalctl -u aiops-traffic --utc` and each run folder:

| Cycle | Run UUID | Start (UTC) | End (UTC) | Status | Cause |
|---|---|---|---|---|---|
| Before step 1 | | | | | Step 1 |
| A | | | | | Step 2 |
| B | | | | | Step 4 |
| C | | | | | Step 6 |
| D | | | running | | Normal service |

### 4.4 Evidence to keep

- Before step 1, after steps 1, 2 and 6: image ID and digest, opt-in, mounts, volume
  list, `/health`, traffic state. The application had no mount on 28 December, so
  volume preservation means an identical empty mount list and volume inventory.
- Run folder `/srv/aiops/data/runs/UUID/`: `sha256sum -c SHA256SUMS`, then UUID,
  phase times and config hash to M2. M2 alone qualifies and imports.
- M4 chain: `deploy/m4/node0/collect-evidence.sh` on node0, at least 15 minutes after
  recovery starts (3 healthy windows, ML wait, then up to 5 minutes of grouping).

| Observation (UTC) | Expected | Measured |
|---|---|---|
| Fault start T0 (`gate_armed`) | | |
| Incident `availability` on `s3.lab-api` recorded | T0 + 5 to 7 min | |
| `firing` receipt stored | about 1 min later | |
| Gate cleared T1 | T0 + 10 min | |
| Incident resolved | T1 + 5 to 7 min | |
| `resolved` receipt stored | up to 5 min later | |

Expected times are derived from the configuration; they are not measurements.

### 4.5 Cancelling and rolling back safely

**Gate: never roll back during a scenario or its recovery.** All five conditions must
hold, checked on node2 inside the slot, just before step 6:

```sh
systemctl is-active aiops-app-experiment-UUID                       # inactive
sudo ls /srv/aiops/data/runs/UUID/run.finished.ndjson               # present
sudo ls /var/lib/aiops-application-degradation/pending.json         # absent
sudo docker ps --format '{{.Names}}' | grep '^aiops-k6-'            # aiops-k6-continuous only
curl -fsS http://10.10.1.3:8081/health                              # HTTP 200
```

If no scenario was launched, only the last three apply. `deactivating` means recovery
is still running: wait, do not stop the unit.

This check is manual for a reason. The shared lock refuses a rollback while the
scenario or its recovery process runs, but `deploy_lab.py` does not read the
degradation pending file. If recovery failed and released the lock, a rollback would be
accepted, would replace the container, and the recovery would then refuse to finish
because the container identity changed. Adding that check to the helper is suggested to
M1 as a separate change.

**Then decide from the real state**, read with
`sudo cat /var/lib/aiops-lab-release/state.json`:

| State found | Action | Result for #7 |
|---|---|---|
| No `state.json`, no release pending file: nothing deployed | Nothing. Do not run step 6 | Not validated, new slot |
| `current` = N-1, `previous` = bootstrap (`release` is null) | **Keep N-1. Do not run step 6**: it would restore the old `:dev` image. Check health, opt-in off and traffic | Deployment validated, rollback still missing |
| `current` = N, `previous` = N-1 | Gate, then step 6 | Deployment and rollback validated |
| `current` = N-1, `previous` = null | Already rolled back. Nothing to run | Validated |
| Release `pending.json` exists | Stop and tell M1 which step was interrupted. Step 6 restores the version active **before** that step: N-1 if step 2 was interrupted, the bootstrap image if step 1 was. Run it only with M1's agreement | Depends on the step |
| Degradation pending file exists | **No rollback.** Keep everything, report to M1 and M3 | On hold |

The first four rows were [simulated](evidence/delegated-20270101/rollback-states.json)
with the reviewed helper and the fake backend of its tests. If the gate is not met
before the end of the slot, tell M3 that node2 is not released yet: a late handover is
safer than an interrupted recovery.

## 5. Monitoring recovery (#8)

Rehearsal of the unchanged runner in a disposable VM, 1 January 23:44 to 23:45 UTC:

| Exercise | Fault observed | Recovery with a fresh sample | Volume kept |
|---|---|---:|---|
| Prometheus clone stopped 10 s | yes | 2.44 s | yes |
| Exporter disconnected 10 s (`up` 1, 0, 1) | yes | 6.43 s | yes |
| Explicit restore, nothing broken | not applicable | 0.14 s | yes |

These figures check the procedure, **not node2**. The images were assembled from
the official binaries because the registry was unreachable.

### On node2, inside the agreed slot only

Run this after step 6 of section 4, never beside the degradation experiment.

1. Pull the approved image and record its digest. It must equal the digest of the
   same tag on node0; otherwise stop and report to M1.

   ```sh
   sudo docker pull prom/prometheus:v3.17.0      # node2 only
   sudo docker image inspect -f '{{join .RepoDigests " "}}' prom/prometheus:v3.17.0   # node0 and node2
   ```

2. Run `monitoring-clone.yml` with `prepare`, `clone-monitor-failure`,
   `clone-network-negative` and `clone-rollback`, each with
   `-e recovery_execute=true`, as documented in the
   [#91 runbook](../m1/monitoring-recovery-issue8.md). Save each output off the node.
3. Stop the clone **before the slot ends**:

   ```sh
   sudo flock -n /run/lock/aiops-lab-scenario.lock \
     docker compose -p aiops-recovery-clone \
     -f /srv/aiops/recovery-clone/compose.yml stop --timeout 30
   ```

4. Check that nothing runs and that everything is kept:

   ```sh
   sudo docker ps -a --filter label=com.docker.compose.project=aiops-recovery-clone \
     --format '{{.Names}} {{.Status}}'                       # two lines, both Exited
   sudo docker volume ls -q --filter name=aiops-recovery-clone_data    # one line
   ```

5. Tell M3 the clone is stopped. The slot is released only after this check.

Stop behaviour, [rehearsed](evidence/delegated-20270101/rehearsal-clone-stop.json)
in the disposable VM:

- If the scenario lock is held, the command refuses and changes nothing. Do not
  force it; report to M3.
- Expected exit codes are 0 for Prometheus and 143 for the exporter (normal SIGTERM).
- Containers, network and volume stay. The restart policy is `no`, so the clone stays
  stopped after a Docker restart.
- These commands match the collection guard's conflict list. Run them, including the
  checks in step 4, only inside the slot.
- Never use `down`, `down -v`, `rm` or `prune`: they remove containers or the volume.
- A later `clone-rollback` starts the clone again. It needs a new slot, and the clone
  keeps only one hour of data, so old samples can expire. The saved outputs of step 2
  are the lasting evidence.

Resource use on 28 December (30 s, all monitoring containers, % of host): CPU
0.152 / 0.043 / 0.050 and, on node0, memory 0.181. This is an observation, not a
measured overhead.

## 6. Decisions from M1 (2 January 2027)

| Point | Decision | Effect on acceptance |
|---|---|---|
| Exporter restart (#8) | No production exporter restart during the scientific campaign; use an isolated environment | Covered by the clone only. Recovery of a production exporter remains **not measured** |
| Overhead comparison (#8) | Keep the 28 December measurements with their limits | 30 s observation under the existing workload; no baseline without monitoring, no p95, **no causal overhead claim** |
| Prometheus image on node2 | Pull approved, in a slot agreed with M3 | Section 5, step 1 |
| Clone after the tests | Stop it, keep evidence and volumes, disturb no later collection | Section 5, steps 3 to 5 |

M1 also asked that execution slots be agreed directly with M3. M2 asked that no
maintenance or application degradation overlap a scientific collection.

Issues #4 to #8 stay open until the missing live evidence is attached and reviewed.
