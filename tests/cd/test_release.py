"""No network, Docker daemon, credentials or external packages required."""
import hashlib
import io
import tarfile
import tempfile
import json
from pathlib import Path
import re
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "deploy/cd"))
import release

WORKFLOW = (ROOT / ".github/workflows/cd-images.yml").read_text()
COMMIT = "b83b00f5a61660fa338c580a4ff209a0e51c402b"


def digest(raw):
    return "sha256:" + hashlib.sha256(raw).hexdigest()


CONFIG = digest(b"offline config fixture")
RAW = json.dumps({"schemaVersion": 2, "config": {"digest": CONFIG}}).encode()
PUSH = f"sha-{COMMIT}: digest: {digest(RAW)} size: {len(RAW)}".encode()
ENV = dict(COMMIT=COMMIT, CONFIG=CONFIG, CI_ID="41", CI_ATTEMPT="2",
           GITHUB_RUN_ID="52", GITHUB_RUN_ATTEMPT="1")
RUN = dict(name="CI", path=".github/workflows/ci.yml", event="push",
           head_branch="main", status="completed", conclusion="success",
           id=41, run_attempt=2, head_sha=COMMIT,
           repository={"full_name": release.REPO}, head_repository={"full_name": release.REPO})


def candidate():
    with patch.object(release, "docker", side_effect=[PUSH, RAW, b"", RAW]):
        return release.publish(ENV)


class ReleaseTests(unittest.TestCase):
    def test_archive_config_identity(self):
        label = "org.opencontainers.image.revision"
        config = {"os": "linux", "architecture": "amd64", "config": {"Labels": {label: COMMIT}}}
        tag = f"{release.IMAGE}:sha-{COMMIT}"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "lab.tar"

            def write_archive(tags, metadata):
                raw = json.dumps(metadata, indent=2).encode()
                entry = {"RepoTags": tags, "Config": "blobs/config"}
                with tarfile.open(path, "w") as archive:
                    for name, content in [("manifest.json", json.dumps([entry]).encode()),
                                          ("blobs/config", raw)]:
                        info = tarfile.TarInfo(name)
                        info.size = len(content)
                        archive.addfile(info, io.BytesIO(content))
                return digest(raw)

            expected = write_archive([tag], config)
            self.assertEqual(release.archive_config(path, COMMIT), expected)
            for tags, metadata in [(["wrong"], config), ([tag], dict(config, architecture="arm64")),
                                   ([tag], dict(config, config={"Labels": {label: COMMIT[::-1]}}))]:
                write_archive(tags, metadata)
                with self.assertRaises(ValueError):
                    release.archive_config(path, COMMIT)

    def test_push_receipt_required_before_promotion(self):
        for receipt in (b"", PUSH + b"\n" + PUSH, PUSH.replace(digest(RAW).encode(), CONFIG.encode())):
            with patch.object(release, "docker", side_effect=[receipt, RAW]) as docker:
                with self.assertRaises(ValueError):
                    release.publish(ENV)
                self.assertLessEqual(docker.call_count, 2)

    def test_exact_ci_attempt(self):
        release.check_ci(RUN, ENV)
        for key, value in dict(event="pull_request", head_branch="topic", id=3, run_attempt=1,
                               path="other.yml", conclusion="failure", status="in_progress",
                               head_sha=COMMIT[::-1], head_repository={"full_name": "fork/x"},
                               repository={"full_name": "other/x"}, name="other").items():
            with self.subTest(key=key), self.assertRaises(ValueError):
                release.check_ci(dict(RUN, **{key: value}), ENV)

    def test_same_digest_promoted_without_build(self):
        with patch.object(release, "docker", side_effect=[PUSH, RAW, b"", RAW]) as docker:
            data = release.publish(ENV)
        self.assertEqual(data["image"], release.IMAGE + "@" + digest(RAW))
        self.assertEqual(data["version"], "v0.52.1")
        self.assertEqual(data["commit"], COMMIT)
        calls = [c.args for c in docker.call_args_list]
        self.assertEqual(calls[0], ("push", "--platform", "linux/amd64", release.IMAGE + ":sha-" + COMMIT))
        self.assertEqual(calls[2], ("buildx", "imagetools", "create", "--prefer-index=false",
                                    "--tag", release.IMAGE + ":v0.52.1", data["image"]))
        self.assertEqual(calls[3][-1], release.IMAGE + ":v0.52.1")
        self.assertNotIn("build", [c[0] for c in calls])

    def test_config_mismatch_blocks_promotion(self):
        with patch.object(release, "docker", side_effect=[PUSH, RAW]) as docker:
            with self.assertRaises(ValueError):
                release.publish(dict(ENV, CONFIG=digest(b"other config")))
            self.assertEqual(docker.call_count, 2)

    def test_changed_registry_bytes_rejected(self):
        with patch.object(release, "docker", side_effect=[PUSH, RAW, b"", RAW + b" "]):
            with self.assertRaises(ValueError):
                release.publish(ENV)

    def test_reject_invalid_fields(self):
        valid = candidate()
        for key, value in dict(schema_version=True, ci_run=0, release_attempt="1",
                               service="etl", commit=COMMIT[:7], source="fork/repo",
                               scan="skipped", version="v0.52.2", password="unexpected").items():
            with self.subTest(key=key), self.assertRaises(ValueError):
                release.validate(dict(valid, **{key: value}))
        for key in valid:
            with self.assertRaises(ValueError):
                release.validate({k: v for k, v in valid.items() if k != key})

    def test_reject_mutable_or_foreign_images(self):
        valid = candidate()
        image = valid["image"]
        for bad in [release.IMAGE, release.IMAGE + ":latest", release.IMAGE + ":sha-" + COMMIT,
                    image.replace("ghcr.io", "evil.io"), image.replace("aliiios", "another"),
                    image.replace("lab-api", "other"), image.replace("@", ":dev@"),
                    image[:-1], image + "\n", image.upper(), image.replace("sha256", "sha512")]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                release.validate(dict(valid, image=bad))

    def test_duplicate_keys(self):
        with self.assertRaises(ValueError):
            json.loads('{"image":"a","image":"b"}', object_pairs_hook=release.unique_keys)

    def test_schema_independently(self):
        try:
            from jsonschema import Draft7Validator
        except ImportError:
            self.skipTest("optional jsonschema unavailable")
        Draft7Validator.check_schema(release.SCHEMA)
        validator = Draft7Validator(release.SCHEMA)
        data = candidate()
        validator.validate(data)
        for bad in [dict(data, version=data["version"] + "\n"),
                    dict(data, image=release.IMAGE + ":latest"), dict(data, secret="x"),
                    dict(data, image=data["image"].replace("ghcr.io", "evil.io"))]:
            self.assertFalse(validator.is_valid(bad))


class WorkflowTests(unittest.TestCase):
    def test_actions_are_pinned(self):
        refs = re.findall(r"uses: (\S+)", WORKFLOW)
        self.assertTrue(refs)
        for ref in refs:
            self.assertRegex(ref, r"^[\w/-]+@[a-f0-9]{40}$")

    def test_gate_and_scope(self):
        scan, publish = WORKFLOW.split("\n  publish:")
        self.assertIn("workflow_run:", scan)
        for guard in ["event == 'push'", "head_branch == 'main'", "conclusion == 'success'",
                      "head_repository.full_name == github.repository", "path == '.github/workflows/ci.yml'"]:
            self.assertIn(guard, scan)
        self.assertNotIn("packages: write", scan)
        self.assertIn("needs: scan", publish)
        self.assertIn("packages: write", publish)
        self.assertIn("--severity CRITICAL", scan)
        self.assertIn("--exit-code 1", scan)
        self.assertLess(scan.index("trivy image"), scan.index("actions/upload-artifact"))
        self.assertLess(publish.index("check-ci"), publish.index("docker login"))
        self.assertIn("--password-stdin", publish)
        self.assertNotIn("docker build ", publish)
        self.assertEqual(WORKFLOW.count("persist-credentials: false"), 2)

    def test_shell_syntax(self):
        scripts = re.findall(r"^        run: \|\n((?:          .*\n)+)", WORKFLOW, re.M)
        self.assertEqual(len(scripts), 6)
        for script in scripts:
            subprocess.run(["bash", "-n"], input=script, text=True, check=True)

    def test_scanner_failure_blocks_job(self):
        script = next(s for s in WORKFLOW.split("        run: |\n") if "trivy image" in s)
        script = script.split("      - uses:")[0]
        for code in (0, 1, 2):
            stub = f'trivy() {{ return {code}; }}\n'
            result = subprocess.run(["bash", "-eo", "pipefail", "-c", stub + script],
                                    env={"RUNNER_TEMP": str(ROOT)})
            self.assertEqual(result.returncode, code)

    def test_ci_cli_rejects_untrusted_event(self):
        for event, expected in [("push", 0), ("pull_request", 1)]:
            result = subprocess.run(
                [sys.executable, "-B", "deploy/cd/release.py", "check-ci"],
                env=ENV, cwd=ROOT, input=json.dumps(dict(RUN, event=event)),
                text=True, capture_output=True)
            self.assertEqual(result.returncode, expected)
