# M1 issue #7 · CD2 and CD3

## Scope and trust boundary

`.github/workflows/cd-images.yml` prepares a lab-api release for linux/amd64.
It never connects to a node. Deployment remains a separate operator decision.

The default branch must be `main` in `aliiios/aiops-pfs`. Protect it with review,
especially for workflow changes, release tooling, tests and the Docker build
context. Restrict package write access to trusted publishers. Enable GitHub
Actions, allow the pinned actions and grant this repository Actions write
access to the GHCR package if it already exists. The hosted runner needs
Docker with Buildx and support for `docker push --platform`, Python 3,
GitHub CLI, Docker Hub, GHCR, Trivy releases and vulnerability databases.
No personal access token or server secret is required.

The workflow accepts only completed successful same-repository `push` runs
of `CI` from `.github/workflows/ci.yml` on main. Both jobs check out
`workflow_run.head_sha` and verify HEAD. The publisher rechecks the exact
run ID, attempt, source, event, status and SHA through GitHub's API and
requires that commit to still be the main tip immediately before login.
A newer push can supersede a queued release. A failed or skipped job
produces no approved release. There is no manual ref input or PR publication.

## Release procedure

1. After review and merge, locate the successful main push in **CI**.
   Follow **Lab image release** for the same upstream commit. No Git tag is required.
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
