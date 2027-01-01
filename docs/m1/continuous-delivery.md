# M1 issue #7 · CD2 and CD3

## Scope and trust boundary

`.github/workflows/ci.yml` runs CI, then a security scan, then independent lab-api and ML-worker
publication for linux/amd64. The former `cd-images.yml` workflow is removed.
It never connects to a node. Deployment remains a separate operator decision.

The default branch must be `main` in `aliiios/aiops-pfs`. Protect it with review,
especially for workflow changes, release tooling, tests and the Docker build
context. Restrict package write access to trusted publishers. Enable GitHub
Actions, allow the pinned actions and grant this repository Actions write
access to the GHCR package if it already exists. The hosted runner needs
Docker with Buildx and support for `docker push --platform`, Python 3,
GitHub CLI, Docker Hub, GHCR, Trivy releases and vulnerability databases.
No personal access token or server secret is required.

The single workflow runs five unchanged required checks: `Infrastructure
validation`, `ML validation`, `API validation`, `Data validation` and
`PostgreSQL integration tests`. Their display names and the workflow name
`CI` remain stable for branch protection; existing test/build/validation steps
are retained. Only `pull_request` and `push` to main trigger this workflow:
there is no second workflow_run release, branch push duplicate for an open PR,
manual publication trigger or pull_request_target execution. Superseded PR
runs are cancelled by PR number. Main runs serialize without cancelling an
in-progress publisher; stale commits fail the current-main check before login.

`scan` needs all five CI jobs to succeed, and `publish` needs all five plus
`scan`. Both jobs independently require a same-repository push to main and
check out `github.sha`, never a caller-provided ref. PR/fork CI runs no release
jobs and receives no package-write token. All jobs have only contents:read;
each publisher additionally gets actions:read and packages:write. Global
permissions are empty. Existing check names `scan` and `publish` are retained.

Before GHCR login the publisher verifies its exact active workflow run ID,
attempt, repository/head repository, event, workflow path, main branch and SHA
through GitHub's API. It reads jobs from the exact-attempt endpoint and requires
one completed successful result for every CI check and scan, matching run ID
and commit. Missing, duplicate, skipped, cancelled, failing, foreign or truncated
job responses fail closed. The workflow itself is still in progress while its
publisher executes, so whole-workflow success cannot be the pre-publication
gate. The old strict `check-ci` validator remains available for completed
historical CI evidence; the new `check-pipeline` validator checks active-run
dependencies. Neither bypasses the current-main-tip check.

Release manifests keep schema v1, immutable image references and version
format unchanged. For unified runs `ci_run == release_run` and
`ci_attempt == release_attempt`; historical two-workflow manifests remain valid.
Image scan/archive/config/registry/promotion digest checks and artifact retention
remain unchanged. No existing registry image or release manifest is rewritten.

## Release procedure

1. After review and merge, follow the trusted main push in **CI**: all five
   validation jobs, then **scan**, then **publish**. No Git tag is required.
   The completed run must succeed before its release artifact is accepted.
2. Confirm the read-only job passed. It builds once from `lab/app`, scans
   the saved image with Trivy including unfixed CRITICAL vulnerabilities
   and fails on scanner errors. The job transfers only the image tar for
   one day. Keep the build context free of credentials and private files.
3. The publisher verifies the checksum and re-exports the loaded tag.
   Both archives must contain one linux/amd64 image with the expected
   tag, revision label and identical config digest. This avoids relying
   on backend-specific Docker image IDs. These checks run before
   logging into GHCR with the job token over standard input. Only this job
   receives `packages: write`. Docker credentials stay in a temporary
   directory and are removed on exit. Never enable shell tracing or upload
   runner directories, Docker configuration or environment dumps.
4. The publisher pushes `ghcr.io/aliiios/aiops-lab-api:sha-<full-commit>`.
   It compares the raw registry manifest hash to the push receipt and
   the registry config digest to the scanned archive config hash.
   Missing or ambiguous receipts stop promotion. Buildx copies the
   verified manifest digest to
   `v0.<release-run-id>.<attempt>` without rebuilding or wrapping it in
   an index. The publisher reads the version tag back and requires the
   identical manifest digest. Versioning is automatic within this run.
5. From the **successful** release run download and extract
   `lab-release-<run-id>-<attempt>`. Keep `release.json` with the approved
   release record before Actions retention expires (requested 90 days,
   subject to repository policy). From the repository root run

   ```sh
   python3 deploy/cd/release.py validate /path/to/release.json
   ```

6. Compare `source`, `commit`, `ci_run`, `ci_attempt`, `release_run` and
   `release_attempt` with the trusted Actions records. Check the registry
   version digest against `image`. Only the full `ghcr.io/aliiios/aiops-lab-api@sha256:…`
   reference may be handed to future deployment tooling. Retain approved
   images and manifests for N and N-1 outside temporary transfer storage.

## ML worker image publication

The same workflow adds `ML security scan` (`ml_scan`) and `ML image publication`
(`ml_publish`). Both require the five unchanged CI checks and a trusted main
push; the publisher also requires its own scan. Lab `scan`/`publish`, artifacts
and release schema remain unchanged. The two publishers have separate
concurrency groups. PRs run the existing ML tests plus the actual image smoke,
with no registry writes.

The ML scan job builds M3's existing `ml/Dockerfile` once, using locked
requirements, an explicit `UV_VERSION` and OCI source/revision labels. The
Docker context excludes models, datasets, credentials and local environments.
Before scanning, an offline smoke checks the canonical entrypoint, public
configuration imports and UID/GID 10001 under read-only, capability-free,
2-CPU/2-GiB/no-swap/PIDs-128 constraints. It neither loads a model registry nor
starts inference or accesses PostgreSQL or held-out data. Trivy must complete
without CRITICAL findings, including unfixed findings. Only then is the exact
archive transferred for publication (one-day retention).

The ML publisher checks archive SHA-256 and exported config identity before
loading, checks the loaded image again, and verifies the exact active run,
attempt, successful dependencies and current main tip before GHCR login.
`deploy/cd/ml_release.py` reuses the lab publisher's registry manifest/config
checks and promotion without rebuilding. It publishes
`ghcr.io/aliiios/aiops-ml:sha-<full-commit>` and `v0.<run-id>.<attempt>`; only the
verified `ghcr.io/aliiios/aiops-ml@sha256:...` reference identifies the release.

Download `ml-release-<run-id>-<attempt>` from the trusted successful workflow
and retain its `ml-release.json` and `SHA256SUMS` outside Actions retention
(requested 90 days). In that extracted directory, run:

```sh
sha256sum -c SHA256SUMS
python3 /path/to/aiops/deploy/cd/ml_release.py validate ml-release.json
```

The strict `ml-release.schema.json` receipt records `source_commit`, OCI source,
image manifest digest, scanned config digest/archive hash, UV version, runtime
identity, CI run/attempt and release run/attempt. Compare them with the trusted
Actions record and registry digest; checksums alone do not authenticate the
artifact. SHA/version tags can move after a rebuild, so retain approved N/N-1
digests and receipts.

This receipt proves image publication, and does not approve deployment or a
model registry. The existing [S2 worker procedure](ml-worker-s2.md) still
requires a separately approved digest, dual-profile scientific registry and
operator manifest. There is no server deployment, worker activation, model
upload or automatic approval in CI.

## Failure handling and limits

The CLI enforces the flat Draft 7 schema in `deploy/cd/release.schema.json`,
rejects duplicate keys and checks version consistency. Format validation
alone cannot authenticate a downloaded file or establish scan provenance.
Use only artifacts from the trusted successful run. Never accept a tag,
an arbitrary artifact URL or a manually edited manifest.

If scanning fails, review the log, fix the image or scanner availability
and obtain a passing run. If promotion or artifact upload fails, a tag
may already exist. Treat it as incomplete. Retry the failed publisher
within the archive retention window or rerun the whole workflow for the
current main tip. A full rerun builds and scans again. The existing
Dockerfile uses a mutable base tag, so rebuilding the same commit can
change its SHA tag's target. Only the verified digest identifies a release.
Independent release signing, base-image digest pinning and multi-platform
support remain outside this milestone. Controlled lab deployment, smoke and
N-1 rollback are now implemented in
[the issue #7 completion guide](continuous-delivery-issue7.md); activation
and live rollback validation require separate approval.

## Offline regression checks

```sh
python3 -B -m unittest discover -s tests/cd -v
```

Python 3 and Bash suffice. With the optional installed `jsonschema` package
the suite also checks the schema independently. Registry responses and
scanner exits are simulated. No local Docker access is required.

## Action pin review

Upstream commits for [checkout](https://github.com/actions/checkout/commit/3d3c42e5aac5ba805825da76410c181273ba90b1),
[setup-trivy](https://github.com/aquasecurity/setup-trivy/commit/3fb12ec12f41e471780db15c232d5dd185dcb514),
[upload-artifact](https://github.com/actions/upload-artifact/commit/cf430e030ddbb5b0abf93d22962f4752f3646cd9)
and [download-artifact](https://github.com/actions/download-artifact/commit/9000827ccba6bdab643e8b6fd33ac0654aef8333)
are pinned in the workflow. Review updates against upstream before
changing a pin. The scanner is [Trivy v0.77.0](https://github.com/aquasecurity/trivy/releases/tag/v0.77.0).
