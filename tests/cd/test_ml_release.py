"""Synthetic image/registry fixtures only; no models, datasets, Docker or GHCR."""

import copy
import hashlib
import io
import json
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "deploy/cd"))
import ml_release as m
import release
from test_release import COMMIT, WORKFLOW, workflow_job

ENV = {
    "COMMIT": COMMIT,
    "CONFIG": "sha256:" + "c" * 64,
    "ARCHIVE": "a" * 64,
    "UV_VERSION": "0.10.2",
    "CI_ID": "52",
    "CI_ATTEMPT": "1",
    "GITHUB_RUN_ID": "52",
    "GITHUB_RUN_ATTEMPT": "1",
}
RAW = json.dumps({"schemaVersion": 2, "config": {"digest": ENV["CONFIG"]}}).encode()
DIGEST = "sha256:" + hashlib.sha256(RAW).hexdigest()
PUSH = ("digest: " + DIGEST + " size: " + str(len(RAW))).encode()


def config():
    return {
        "os": "linux",
        "architecture": "amd64",
        "config": {
            "User": "10001:10001",
            "Entrypoint": ["python", "-m", "ml.src.main"],
            "Cmd": ["--help"],
            "WorkingDir": "/app",
            "ExposedPorts": {"9108/tcp": {}},
            "Labels": {
                "org.opencontainers.image.source": m.SOURCE,
                "org.opencontainers.image.revision": COMMIT,
                "io.aiops.build.uv-version": ENV["UV_VERSION"],
            },
        },
    }


def candidate():
    with patch.object(release, "docker", side_effect=[PUSH, RAW, b"", RAW]):
        return m.publish(ENV)


class MLReleaseTests(unittest.TestCase):
    def test_runtime_archive_requires_exact_ml_identity_and_lab_defaults_are_unchanged(
        self,
    ):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "image.tar"

            def archive(value, tag=m.IMAGE + ":sha-" + COMMIT):
                raw = json.dumps(value).encode()
                with tarfile.open(path, "w") as tar:
                    for name, content in [
                        (
                            "manifest.json",
                            json.dumps(
                                [{"RepoTags": [tag], "Config": "config.json"}]
                            ).encode(),
                        ),
                        ("config.json", raw),
                    ]:
                        info = tarfile.TarInfo(name)
                        info.size = len(content)
                        tar.addfile(info, io.BytesIO(content))
                return "sha256:" + hashlib.sha256(raw).hexdigest()

            expected = archive(config())
            self.assertEqual(m.archive_config(path, ENV), expected)
            for key, bad in [
                ("User", "0"),
                ("Entrypoint", ["sh"]),
                ("Cmd", []),
                ("WorkingDir", "/tmp"),
                ("ExposedPorts", {"8080/tcp": {}}),
            ]:
                value = config()
                value["config"][key] = bad
                archive(value)
                with self.subTest(key=key), self.assertRaises(ValueError):
                    m.archive_config(path, ENV)
            for key, bad in [
                ("org.opencontainers.image.source", "https://other/repo"),
                ("org.opencontainers.image.revision", "a" * 40),
                ("io.aiops.build.uv-version", "other"),
            ]:
                value = config()
                value["config"]["Labels"][key] = bad
                archive(value)
                with self.subTest(label=key), self.assertRaises(ValueError):
                    m.archive_config(path, ENV)
            archive(config(), release.IMAGE + ":sha-" + COMMIT)
            with self.assertRaises(ValueError):
                m.archive_config(path, ENV)
            self.assertTrue(release.IMAGE.endswith("aiops-lab-api"))

    def test_publication_binds_scanned_digest_source_and_deployment_image_contract(
        self,
    ):
        with patch.object(
            release, "docker", side_effect=[PUSH, RAW, b"", RAW]
        ) as docker:
            value = m.publish(ENV)
        m.validate(value)
        self.assertEqual(value["image"], m.IMAGE + "@" + DIGEST)
        self.assertEqual(value["source_commit"], COMMIT)
        self.assertEqual(value["archive_sha256"], ENV["ARCHIVE"])
        self.assertEqual(value["config_digest"], ENV["CONFIG"])
        self.assertEqual(
            docker.call_args_list[0].args,
            ("push", "--platform", "linux/amd64", m.IMAGE + ":sha-" + COMMIT),
        )
        self.assertNotIn("build", [c.args[0] for c in docker.call_args_list])
        self.assertEqual(docker.call_args_list[2].args[-1], value["image"])
        self.assertEqual(docker.call_args_list[3].args[-1], m.IMAGE + ":v0.52.1")
        from infra.ansible.files.ml_worker_release import approved

        with self.assertRaises(ValueError):
            approved(value)  # Publication grants no model/deployment approval.
        self.assertEqual(release.CI_CHECKS - m.CHECKS, {"scan"})
        self.assertEqual(m.CHECKS - release.CI_CHECKS, {"ML security scan"})

    def test_invalid_evidence_cannot_push_and_corrupt_registry_cannot_promote(self):
        for field, bad in [("ARCHIVE", "bad"), ("UV_VERSION", "latest")]:
            with (
                patch.object(release, "docker") as docker,
                self.assertRaises(ValueError),
            ):
                m.publish({**ENV, field: bad})
            docker.assert_not_called()
        for outputs in ([b"", RAW], [PUSH, PUSH], [PUSH, RAW, b"", RAW + b" "]):
            with (
                patch.object(release, "docker", side_effect=outputs),
                self.assertRaises((ValueError, KeyError)),
            ):
                m.publish(ENV)
        with (
            patch.object(release, "docker", side_effect=[PUSH, RAW]),
            self.assertRaises(ValueError),
        ):
            m.publish({**ENV, "CONFIG": "sha256:" + "d" * 64})

    def test_receipt_schema_rejects_wrong_service_mutable_images_attempts_and_secrets(
        self,
    ):
        value = candidate()
        for key, bad in [
            ("service", "lab-api"),
            ("source_commit", "bad"),
            ("image", m.IMAGE + ":latest"),
            ("user", "0"),
            ("platform", "linux/arm64"),
            ("archive_sha256", "x" * 64),
            ("scan", "skipped"),
            ("ci_run", 51),
            ("ci_attempt", 2),
            ("secret", "not allowed"),
        ]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                m.validate({**value, key: bad})
        for key in value:
            with self.assertRaises(ValueError):
                m.validate({k: v for k, v in value.items() if k != key})

    def test_receipt_matches_independent_draft7_schema(self):
        try:
            import jsonschema
        except ImportError:
            self.skipTest("optional jsonschema unavailable")
        jsonschema.Draft7Validator.check_schema(m.SCHEMA)
        value = candidate()
        jsonschema.validate(value, m.SCHEMA)
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate({**value, "image": m.IMAGE + ":latest"}, m.SCHEMA)
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate({**value, "deployment_approved": True}, m.SCHEMA)

    def test_smoke_is_nonroot_readonly_bounded_offline_and_does_not_load_models(self):
        c = config()
        info = {"Os": c["os"], "Architecture": c["architecture"], "Config": c["config"]}
        with patch.object(
            release,
            "docker",
            side_effect=[
                json.dumps([info]).encode(),
                b"AIOps ML inference worker",
                b"",
            ],
        ) as docker:
            m.smoke(m.IMAGE + ":sha-" + COMMIT, ENV)
        for call in docker.call_args_list[1:]:
            for flag in [
                "--network=none",
                "--read-only",
                "--cpus=2",
                "--memory=2g",
                "--memory-swap=2g",
                "--pids-limit=128",
                "--cap-drop=ALL",
                "--pull=never",
            ]:
                self.assertIn(flag, call.args)
            self.assertNotIn("--mount", call.args)
        self.assertIn("getegid()==10001", docker.call_args.args[-1])
        self.assertNotIn("load_model_registry(", docker.call_args.args[-1])
        with patch.object(release, "docker") as docker, self.assertRaises(ValueError):
            m.smoke(release.IMAGE + ":sha-" + COMMIT, ENV)
        docker.assert_not_called()

    def test_pipeline_rejects_pr_fork_stale_attempt_and_failed_or_missing_ml_scan(self):
        run = {
            "name": "CI",
            "path": ".github/workflows/ci.yml",
            "event": "push",
            "head_branch": "main",
            "head_sha": COMMIT,
            "status": "in_progress",
            "conclusion": None,
            "id": 52,
            "run_attempt": 1,
            "repository": {"full_name": release.REPO},
            "head_repository": {"full_name": release.REPO},
        }
        jobs = [
            {
                "name": name,
                "status": "completed",
                "conclusion": "success",
                "run_id": 52,
                "head_sha": COMMIT,
            }
            for name in m.CHECKS
        ]
        payload = {"run": run, "jobs": {"jobs": jobs, "total_count": len(jobs)}}
        m.check_pipeline(payload, ENV)
        for field, bad in [
            ("event", "pull_request"),
            ("head_branch", "topic"),
            ("head_repository", {"full_name": "fork/repo"}),
            ("run_attempt", 2),
        ]:
            p = copy.deepcopy(payload)
            p["run"][field] = bad
            with self.assertRaises(ValueError):
                m.check_pipeline(p, ENV)
        for bad in ["failure", "skipped", "cancelled", None]:
            p = copy.deepcopy(payload)
            next(j for j in p["jobs"]["jobs"] if j["name"] == "ML security scan")[
                "conclusion"
            ] = bad
            with self.assertRaises(ValueError):
                m.check_pipeline(p, ENV)
        p = copy.deepcopy(payload)
        next(j for j in p["jobs"]["jobs"] if j["name"] == "ML security scan")[
            "name"
        ] = "scan"
        with self.assertRaises(ValueError):
            m.check_pipeline(p, ENV)


class MLWorkflowTests(unittest.TestCase):
    def test_trust_permissions_artifacts_and_no_automatic_deployment(self):
        scan, publish = workflow_job("ml_scan"), workflow_job("ml_publish")
        for job in (scan, publish):
            for guard in (
                "github.event_name == 'push'",
                "github.ref == 'refs/heads/main'",
                "github.repository == 'aliiios/aiops-pfs'",
            ):
                self.assertIn(guard, job)
        self.assertIn("needs: [infrastructure, ml, api, data, postgres]", scan)
        self.assertIn(
            "needs: [infrastructure, ml, api, data, postgres, ml_scan]", publish
        )
        self.assertNotIn("packages: write", scan)
        self.assertIn("packages: write", publish)
        self.assertIn("docker build --platform linux/amd64", scan)
        self.assertNotIn("docker build ", publish)
        self.assertLess(scan.index("ml_release.py smoke"), scan.index("docker save"))
        self.assertLess(
            scan.index("trivy image"), scan.index("actions/upload-artifact")
        )
        self.assertLess(
            publish.index('sha256sum "$archive"'), publish.index("docker load")
        )
        self.assertLess(
            publish.index("ml_release.py archive-config"), publish.index("docker load")
        )
        self.assertLess(publish.index("check-pipeline"), publish.index("docker login"))
        self.assertLess(
            publish.index("git/ref/heads/main"), publish.index("docker login")
        )
        self.assertIn(
            "ml-release-${{ github.run_id }}-${{ github.run_attempt }}", publish
        )
        self.assertIn("SHA256SUMS", publish)
        self.assertNotIn("ansible-playbook", WORKFLOW)
        self.assertNotIn("pull_request_target:", WORKFLOW)
        self.assertIn(
            "concurrency: lab-release-${{ github.sha }}", workflow_job("publish")
        )
        self.assertIn("concurrency: ml-release-${{ github.sha }}", publish)

    def test_ml_scanner_failure_or_unavailability_stops_the_job(self):
        script = (
            workflow_job("ml_scan")
            .split("      - name: Fail ML publication")[1]
            .split("        run: |\n")[1]
            .split("      - uses:")[0]
        )
        for code in (0, 1, 2):
            p = subprocess.run(
                [
                    "bash",
                    "-eo",
                    "pipefail",
                    "-c",
                    f"trivy() {{ return {code}; }}\n" + script,
                ],
                env={"RUNNER_TEMP": str(ROOT)},
                check=False,
            )
            self.assertEqual(p.returncode, code)
