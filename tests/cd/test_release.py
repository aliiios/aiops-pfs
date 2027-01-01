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
import textwrap
import copy
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "deploy/cd"))
import release

WORKFLOW = (ROOT / ".github/workflows/ci.yml").read_text()
COMMIT = "b83b00f5a61660fa338c580a4ff209a0e51c402b"


def workflow_job(name):
    return re.search(r"^  " + re.escape(name) + r":\n.*?(?=^  [\w-]+:\n|\Z)",
                     WORKFLOW, re.M | re.S)[0]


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
        scan, publish = workflow_job("scan"), workflow_job("publish")
        self.assertFalse((ROOT / '.github/workflows/cd-images.yml').exists())
        self.assertNotIn('workflow_run:', WORKFLOW)
        self.assertIn('needs: [infrastructure, ml, api, data, postgres]', scan)
        for job in (scan, publish):
            for guard in ("github.event_name == 'push'", "github.ref == 'refs/heads/main'",
                          "github.repository == 'aliiios/aiops-pfs'"):
                self.assertIn(guard, job)
        self.assertNotIn("packages: write", scan)
        self.assertIn("needs: [infrastructure, ml, api, data, postgres, scan]", publish)
        self.assertIn("packages: write", publish)
        self.assertIn("--severity CRITICAL", scan)
        self.assertIn("--exit-code 1", scan)
        self.assertLess(scan.index("trivy image"), scan.index("actions/upload-artifact"))
        self.assertLess(publish.index("check-pipeline"), publish.index("docker login"))
        self.assertIn("--password-stdin", publish)
        self.assertNotIn("docker build ", publish)
        self.assertEqual(WORKFLOW.count("persist-credentials: false"), 9)
        self.assertIn("permissions: {}", WORKFLOW)
        self.assertIn("cancel-in-progress: ${{ github.event_name == 'pull_request' }}", WORKFLOW)

    def test_shell_syntax(self):
        scripts = re.findall(r"^        run: \|\n((?:          .*\n|\n)+)", WORKFLOW, re.M)
        self.assertGreaterEqual(len(scripts), 6)
        for script in scripts:
            subprocess.run(["bash", "-n"], input=textwrap.dedent(script), text=True, check=True)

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


class PipelineTrustTests(unittest.TestCase):
    def setUp(self):
        self.env=dict(ENV,CI_ID='52',CI_ATTEMPT='1')
        self.run=dict(RUN,id=52,run_attempt=1,status='in_progress',conclusion=None)
        self.jobs=[dict(name=name,run_id=52,head_sha=COMMIT,status='completed',conclusion='success')
                   for name in release.CI_CHECKS]
        self.payload={'run':self.run,'jobs':{'total_count':len(self.jobs),'jobs':self.jobs}}

    def test_current_pipeline_checks_all_successful_dependencies(self):
        release.check_pipeline(self.payload,self.env)
        for name in release.CI_CHECKS:
            for bad in ('failure','skipped','cancelled','timed_out',None):
                payload=copy.deepcopy(self.payload)
                next(j for j in payload['jobs']['jobs'] if j['name']==name)['conclusion']=bad
                with self.subTest(name=name,bad=bad),self.assertRaises(ValueError):
                    release.check_pipeline(payload,self.env)

    def test_rejects_missing_duplicate_foreign_and_incomplete_jobs(self):
        for change in ('missing','duplicate','foreign_run','foreign_sha','in_progress','pagination'):
            payload=copy.deepcopy(self.payload);jobs=payload['jobs']['jobs']
            if change=='missing':jobs.pop();payload['jobs']['total_count']-=1
            elif change=='duplicate':jobs.append(jobs[0].copy());payload['jobs']['total_count']+=1
            elif change=='foreign_run':jobs[0]['run_id']=99
            elif change=='foreign_sha':jobs[0]['head_sha']=COMMIT[::-1]
            elif change=='in_progress':jobs[0]['status']='in_progress'
            else:payload['jobs']['total_count']+=1
            with self.subTest(change=change),self.assertRaises(ValueError):
                release.check_pipeline(payload,self.env)

    def test_rejects_pr_fork_wrong_ref_attempt_and_finished_workflow(self):
        for key,value in dict(event='pull_request',head_branch='topic',run_attempt=2,
                              status='completed',conclusion='success',head_sha=COMMIT[::-1],
                              head_repository={'full_name':'fork/repo'},path='other.yml').items():
            payload=copy.deepcopy(self.payload);payload['run'][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):
                release.check_pipeline(payload,self.env)
        with self.assertRaises(ValueError):release.check_pipeline(self.payload,dict(self.env,GITHUB_RUN_ID='other'))

    def test_workflow_names_permissions_and_no_server_deployment(self):
        expected=['Infrastructure validation','ML validation','API validation','Data validation',
                  'PostgreSQL integration tests']
        self.assertEqual(release.CI_CHECKS,set(expected)|{'scan'})
        for name in expected:self.assertIn('name: '+name,WORKFLOW)
        self.assertNotIn('ansible-playbook',WORKFLOW)
        self.assertNotIn('pull_request_target:',WORKFLOW)
        self.assertNotIn('workflow_dispatch:',WORKFLOW)
        self.assertEqual(WORKFLOW.count('packages: write'),2)
        self.assertEqual(WORKFLOW.count('actions: read'),2)
        self.assertNotIn('packages: write',workflow_job('ml_scan'))
        self.assertIn('packages: write',workflow_job('ml_publish'))
        publish=workflow_job('publish')
        self.assertIn('attempts/$CI_ATTEMPT/jobs?per_page=100',publish)
        self.assertLess(publish.index('check-pipeline'),publish.index('docker login'))
        self.assertLess(publish.index('git/ref/heads/main'),publish.index('docker login'))
