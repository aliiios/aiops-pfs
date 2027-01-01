# Application interruption: missing features and controlled HTTP degradation

Implemented for review; **not deployed or executed on CloudLab**. Baseline main:
`0fb3bee` (synchronized with merged network integration and archival evidence). This adds `application_degradation`, not another `container_failure`
run, and does not qualify, relabel or repair historical data.

## Why the previous fault windows are partial

Run `216aa51b-be5a-4797-afb5-98d41a8a9986` stopped the real `s3.lab-api`
container. Existing [phase/container evidence](scenario-evidence/2026-12-28/container-failure-details.json)
shows the same container/image exited during fault and recovered afterward.
All 600 fault-phase k6 requests failed to connect; baseline/recovery each had
600 successful requests. [M2's post-import receipt](../m2/evidence/pr87-post-import-readonly-20261228.csv)
reports **0/4 valid, 4/4 partial interior fault windows** (whole run: 10 valid,
6 partial out of 16 fully contained windows).

The narrowly scoped [fresh read-only feature snapshot](evidence/application-interruption-20261230/features-readonly.json)
at **2026-12-30 18:59:32 UTC** establishes the per-metric cause:

| UTC window end on 27 December | CPU / RAM / error counts | Availability / latency counts | Quality |
|---|---|---|---|
| 19:20 transition | 2 / 2 / 2 | 4 / 4 | partial |
| 19:21–19:24, each of four interior fault windows | **0 / 0 / 0** | **4 / 4** | partial |
| 19:25 recovery transition | 1 / 2 / 1 | 4 / 4 | partial |

For those four interior windows CPU, RAM and error ratio are **NULL**;
availability is a measured **0**, and latency is measured Blackbox probe
duration (~1.06–1.14 ms), not successful user-request latency. The snapshot
contains 17 contextual rows, including 19:15, whose minute straddles run start;
the earlier whole-run total excludes that leading window. Provenance/config hash
still matches the original `0ec1bc2a643a23f45178411ee09f67b0292230d7ea4cf6d910cde7f8c5ae76b0`.
The SQL runs inside `READ ONLY`, with bounded timestamps/target and timeout.

[Contract v1](../../contracts/metric.yml) requires all five `lab_api` features,
at least three finite recording samples per closed UTC minute. The stopped
application cannot export its counters; `lab.yml` deliberately removes the
error ratio when the app scrape is down. cAdvisor-derived CPU/RAM disappeared
too, as confirmed by the persisted counts. M3's
[input validator](../../ml/src/input_validation.py) and
[evaluation protocol](../m3/evaluation_protocol_v1.md) do not turn partial
windows into valid model decisions. Longer stops or more identical repetitions
cannot fix this incompatibility. No `or vector(0)`, imputation, cached healthy
values, host-to-application relabelling or profile relaxation is introduced.

## Compatible alternative and its limits

`lab/app/fault.py` implements an **opt-in, local Docker-exec-only gate**.
During the fault, the original process/container keeps running:

- `/` returns actual HTTP **503**; each business request increments the real
  request counter, and only HTTP **5xx** responses increment the server-error
  counter. A normal 404 increments requests only; an injected 503 increments
  both counters. No metric is set to a desired ratio.
- `/health` returns actual **503**, so unchanged Blackbox measures availability=0.
- `/metrics` stays **200**, reports only actual accumulated counters, and is
  excluded from request/error counting, as is `/health`.
- cAdvisor still measures the same container's CPU/RAM. Canonical names,
  `target_id=s3.lab-api`, labels, scrape jobs and recording/alert rules are unchanged.

There is no HTTP administration route and the default image has injection
**disabled**. Controlled deployment records the explicit opt-in separately
from the launcher; the standalone Compose override documents that same setting.
The app module executes as UID65534, writes only its private temporary directory,
uses an atomic gate file, and has a **monotonic, boot-bound expiry**. A corrupt,
expired or rebooted gate restores responses; the supervisor treats unknown gate
state as failure, not successful evidence. A cancellation tombstone fences delayed
same-UUID arm commands. Re-arming the same gate or clearing a foreign UUID fails.

This produces **graceful HTTP service unavailability**, not a dead process or
network transport failure. Probe duration remains the canonical latency
measurement; a fast 503 is not injected slow latency. The new scenario name and
mechanism must remain visible to M2/M3. Approval of this PR does not declare it
scientifically equivalent to `container_failure` or assign any dataset labels.

## Reused infrastructure, execution bounds and recovery

`deploy-application-degradation.yml` stages only the runner, **existing #101/#109
healthy-host conflict/admission helper**, workload, metric contract and rules,
and an unchanged copy of the real M2 consumer modules. The consumer uses its own
virtual environment with the existing pinned `data/etl/requirements.txt`; staging
requires Python venv/pip support and dependency availability. Only
`validate_complete_run` is called: no DB connection, import or approval. Launch
checks the consumer imports before touching traffic.
It neither deploys the app image nor arms a gate. Existing uncommitted container
failure drafts/worktrees are untouched; the dedicated k6 observation format is
adapted from that M1 draft, with a distinct `AD` prefix and scenario name.

`launch-application-degradation.yml` reuses Ansible/systemd launch conventions:

- Explicit launch/window/coordination gates; fresh three-node conflict probes
  covering the full execution/recovery horizon; legacy unfinished UUIDs and
  uncertain maintenance remain blocking. The shared scenario flock is held across
  preparation, injection, recovery and final publication, including manual calls.
- Readiness requires the exact reviewed app-control hash, opt-in enabled, empty
  gate, original running 1-CPU/256MiB app, all five unique fresh canonical series,
  synchronized clock, 1GiB free evidence reserve, and only normal traffic active.
  Each canonical metric is queried separately with a <60s recording timestamp
  check; `timestamp()` drops the metric name and cannot safely process all five
  otherwise identical labelsets together. Each response must contain exactly one
  named series; missing, stale, ambiguous or unhealthy input blocks launch.
- Normal recurring traffic is paused; a dedicated 2 requests/s k6 generator uses
  cached image ID, 0.5 CPU/256MiB, no capabilities, a bounded duration and bounded
  10MiB logs. Unexpected generators abort. Normal traffic and observed requests
  must be restored before any terminal record is published.
- Defaults: **600s baseline + 600s fault + 600s recovery** (30 minutes of phases,
  plus up to ~5 minutes for startup, final k6 summary and cleanup). A first
  qualification pilot can use **300/300/300s** (~15 minutes plus overhead).
  Baseline/recovery bounds are 300–1800s; fault is 300–600s.
- The app gate expires after fault duration +20s, at most **620s** for the launcher
  (hard control maximum630s). Independent of supervisor/SSH availability, it
  returns to normal responses. systemd `RuntimeMaxSec` and `ExecStopPost` clear
  the matching gate and recover traffic after TERM, supervisor death or timeout.
  No SSH, firewall, ETL, PostgreSQL or monitoring service is altered by the runner.
- UUID/start/config/phase boundaries, raw app counters, timestamped k6 observations,
  phase recounts and source/config hashes are preserved. k6 validation requires
  ≥95% expected attempts, no >5s gap and ≥99% expected HTTP status in each phase.
- Cleanup verifies original container identity, health, empty gate and restored
  normal traffic. All evidence is fsynced and checksummed **before** the sole
  atomic `run.finished.ndjson` publication. Failed recovery leaves pending state
  and no terminal record. Interrupted/repeated publication preserves evidence;
  after publication only external pending state may be removed.
- Before the terminal rename, the actual `config.json` SHA-256 must match start,
  pending and terminal records. Archived sources must match the configuration's
  hash map. A private hidden snapshot passes the **real M2**
  `ground_truth_worker.validate_complete_run` parser/hash validation, including
  failure outcomes. Missing consumer dependencies or any disagreement retains
  pending state and leaves the public terminal absent. Retry preserves a staged
  outcome/timeline; after publication checksum and M2 validation run again.
- Recovery intent explicitly distinguishes preparation from traffic-pause intent.
  An interruption after pending publication but before `run.started.ndjson`
  verifies app/gate safety and writes a durable, replay-safe receipt under
  `/var/lib/aiops-application-degradation/preparation-recovery-UUID.json`.
  Preparation files stay byte-for-byte unchanged: **no start, finish or execution
  timeline is fabricated**, and M2 returns no completed run. The directory remains
  audit evidence, cannot be reused, and may still block admission until separately
  reviewed disposition; recovery never hides or moves it. A missing start without
  persisted preparation intent, invalid config or uncertain recovery stays blocked.
  Receipt/unlink interruption is replayable. Started failed attempts use the real
  start and verified cleanup, yielding M2's `aborted`, never `done`.
- `TimeoutStopSec=180` bounds physical recovery plus both bounded consumer checks;
  the gate's independent monotonic expiry and original resource limits remain.

A completed run means the application/traffic experiment and cleanup passed,
not that Prometheus coverage or formal ML qualification is already satisfied.
M2's existing #77/#75 transport/import path can consume the metadata; no sender,
importer, approval or partition assignment is invoked by these playbooks.

## Proposed deployment/collection procedure — requires later approval

1. Review the app change, bounded scenario and M2/M3 semantics. Resolve the
   legacy UUID admission against the [merged archival receipt](legacy-archival-20261230.md);
   this implementation never bypasses or modifies historical evidence. Other
   unfinished or uncertain UUIDs remain blocking.
2. Through the existing [controlled image release/N-1 procedure](continuous-delivery-issue7.md),
   deploy a digest-pinned reviewed image containing `fault.py` with
   `release_allow_degradation=true`. The controlled transaction records
   `AIOPS_ALLOW_DEGRADATION=1` and the reviewed control hash and restores both
   image and opt-in on rollback; ordinary deployment explicitly disables it.
   This is a separate approved app recreation, never done by the scenario launcher.
   Keep canonical Blackbox routing direct to `10.10.1.3:8081/health`; do not overlap
   the network-proxy experiment. Confirm new image baseline and metrics first.
3. From a reviewed clean checkout, **after separate staging approval**:

   ```bash
   ansible-playbook -i infra/ansible/inventory.ini \
     infra/ansible/deploy-application-degradation.yml \
     --private-key ~/.ssh/project1 \
     --ssh-common-args='-o IdentitiesOnly=yes -o StrictHostKeyChecking=yes -o UpdateHostKeys=no' \
     -e application_degradation_stage=true
   ```

4. After fresh maintenance/conflict checks and **explicit pilot launch approval**,
   use the real agreed window reference (never the placeholder):

   ```bash
   ansible-playbook -i infra/ansible/inventory.ini \
     infra/ansible/launch-application-degradation.yml \
     --private-key ~/.ssh/project1 \
     --ssh-common-args='-o IdentitiesOnly=yes -o StrictHostKeyChecking=yes -o UpdateHostKeys=no' \
     -e application_degradation_launch=true -e application_window_confirmed=true \
     -e application_coordination_ref=REPLACE_WITH_AGREED_M2_M3_WINDOW \
     -e application_baseline_s=300 -e application_fault_s=300 -e application_recovery_s=300
   ```

   Submission returns immediately. Later check
   `journalctl -u aiops-app-experiment-UUID --utc --no-pager` and the immutable
   bundle under `/srv/aiops/data/runs/UUID/`. For the 600/600/600 scientific
   profile, omit the three duration overrides. Do not automatically repeat runs.

5. M2/M3 verify real per-metric raw recording counts and actual ETL feature
   quality over fully contained 60s windows. Exclude transitions, the first120s
   after each phase boundary (rate lookback/settling), and unconfirmed recovery.
   Missing samples stay missing; measure per-metric coverage against95%, separately
   from expected four/required three samples and independent exporter availability.
   Keep chronological boundaries,660s embargo, held-out UUIDs and CF6C exclusions.
   Repetitions/partitions require M2/M3 agreement; three per evaluation partition
   remain a proposal, not automatic assignment.
6. Rollback an active matching gate with the runner's locked `recover --run-id UUID`
   invocation (same staged runner); retain pending state on any uncertainty. After
   the experiment ends, a separately approved N-1 image/Compose rollback can remove
   the opt-in override while preserving all volumes/evidence. No old metadata is
   edited, deleted, imported or rewritten.

## Validation completed locally

- 127 offline/local lab tests passed, including 34 gate/admission/recovery,
  M2 importer, M3 validator and immutable-publication regressions. The HTTP test
  uses only a loopback ephemeral port; no CloudLab scenario was executed.
- 95 selected compatibility tests passed: 31 shared admission, 33 network
  integration, 16 M2 normalization, 13 importer and two recording-contract tests.
  The 15 real M2 transfer/worker regressions and 33 M3 input-validation tests pass.
- Pinned, SHA-256-verified promtool3.17.0 passes the complete recording-rule suite,
  including real-503 and 55 single-metric admission checks across fresh, stale
  and missing inputs with identical canonical labelsets, plus existing
  absent-target/zero-traffic cases.
  Full configuration syntax passes with all four rule files (19 recordings,
  three M4 alerts). No Prometheus configuration/rule source is changed.
- Both new Ansible playbooks pass syntax checks. A controller-only rendering test
  verifies all ten asset hashes, five metric responses and separately quoted
  typed arguments, executing
  only set_fact/assert on localhost. Compose base+opt-in override validates.
- The Infrastructure CI job runs the new regressions with the pinned existing
  contract/consumer dependencies in a dedicated virtual environment (isolated
  Python excludes user-site packages) and validates the opt-in Compose model. The
  existing Data ETL job also runs the real-consumer publication/recovery tests. Existing
  branch-protection check names, security/publication stages and controlled CD
  remain unchanged. PR CI status is reported separately from these local results.
- Historical feature evidence and read-only query script have matching SHA-256
  checksums. No source history, approvals, datasets, partitions or services changed.

## M2/M3 decision still required

M3's PR review accepts **graceful HTTP503 with telemetry alive** as the separate
`application_degradation` mechanism, contingent on live telemetry and phase
qualification. M2/M3 must still approve actual anomalous/transition intervals and
repetition/window qualification; preserve it separately from the historical
process-death run. The implementation is compatible with v1 but does not answer
that scientific-equivalence question on their behalf.

If true process death is mandatory, retain `container_failure` as outage/unknown
coverage evidence. A valid five-feature classifier decision during a stopped
process would require an explicitly versioned missing-data-capable model/profile
or separately defined independently measured features, with synchronized M2/M3
contract, migration and tests. Replacing missing counters with zeros or reusing
host measurements under `s3.lab-api` is not an acceptable decision.
