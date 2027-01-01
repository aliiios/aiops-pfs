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
| #8 Recovery | 30 s resource observation on three nodes; M2 isolated restore | Reviewed clone procedure rehearsed (section 5) | Clone run on node2; items in section 6 |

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
   11 minutes; the sequence below needs about 75 minutes. M3 has to assign a slot.
3. **APT on node2.** `apt-daily-upgrade.timer` was scheduled for 2 January
   06:29 CST, which is **12:29 UTC** ([evidence](../m1/evidence/network-pilot-guard-20270101/evidence.json)).
   Admission for the 600/600/600 profile looks 2,280 s ahead, so a launch between
   11:51 and the end of that job is refused. Recheck the timer.
4. **Use the 600 s fault for the M4 proof.** The ML worker is inactive, so each
   window waits up to 3 minutes. The third failed window is processed about 5 to 7
   minutes after the fault starts. With a 300 s fault the incident would open after
   service is already back.
5. **Order the releases as below.** Rollback consumes the retained slot. Deploying
   the opt-in image first would leave only the local `:dev` bootstrap image as
   fallback, which is not a verified N-1.
6. **Clone image.** `prom/prometheus:v3.17.0` was not cached on node2 on
   28 December. The playbook never pulls, so M1 must approve that pull.

## 3. Releases

| Role | Actions run | Commit | Artifact | Opt-in |
|---|---|---|---|---|
| N-1 | [53177299195](https://github.com/aliiios/aiops-pfs/actions/runs/53177299195) | `47ba4bc` | `lab-release-53177299195-1` | off |
| N | [53177572886](https://github.com/aliiios/aiops-pfs/actions/runs/53177572886) | `34ef0fb` | `lab-release-53177572886-1` | on, for the experiment only |

Control hash of `lab/app/fault.py` (both commits):
`d84ec788381f294be4e75b033be16e9b618320edf383127af60b1d3c247661a2`.
The image digests are in each `release.json`; record them here after download.

## 4. Live sequence (one window covers #6 and #7)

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
# 6. After run.finished.ndjson AND the "resolved" receipt: restore N-1, capability off
ap infra/ansible/release-lab.yml --limit node2 -e release_action=rollback
```

If a step fails:

- Release interrupted (`/var/lib/aiops-lab-release/pending.json` exists): run step 6.
  Traffic stays paused until the restored state is confirmed.
- Scenario interrupted: the gate expires by itself (620 s at most) and systemd runs
  the recovery. If its pending file remains, keep it and report to M1.
- Admission refused: do not retry in a loop; report the finding to M3.

Evidence to keep:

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

## 5. Monitoring recovery (#8)

Rehearsal of the unchanged runner in a disposable VM, 1 January 23:44 to 23:45 UTC:

| Exercise | Fault observed | Recovery with a fresh sample | Volume kept |
|---|---|---:|---|
| Prometheus clone stopped 10 s | yes | 2.44 s | yes |
| Exporter disconnected 10 s (`up` 1, 0, 1) | yes | 6.43 s | yes |
| Explicit restore, nothing broken | not applicable | 0.14 s | yes |

These figures check the procedure, **not node2**. The images were assembled from
the official binaries because the registry was unreachable. On node2, in the
agreed window, run `monitoring-clone.yml` with `prepare`,
`clone-monitor-failure`, `clone-network-negative` and `clone-rollback`, each with
`-e recovery_execute=true`, as documented in the
[#91 runbook](../m1/monitoring-recovery-issue8.md).

Resource use on 28 December (30 s, all monitoring containers, % of host): CPU
0.152 / 0.043 / 0.050 and, on node0, memory 0.181. This is an observation, not a
measured overhead.

## 6. Decisions for M1

1. Issue #8 asks for an exporter restart, but the delegation forbids disrupting
   live monitoring. M4 will not restart one without an explicit exception.
2. No reviewed procedure exists for the matched-workload overhead comparison.
   Accept the 28 December observation with its limitation, or keep the gap open.
3. Approve the Prometheus image pull on node2 (finding 6).
4. The clone has no reviewed removal procedure. Decide whether it stays on node2
   after the exercise; its two containers would otherwise keep running.

Issues #4 to #8 stay open until the missing live evidence is attached and reviewed.
