"""Lab release policy and CLI. Only the publish command accesses Docker."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile

REPO = "aliiios/aiops-pfs"
IMAGE = "ghcr.io/aliiios/aiops-lab-api"
SCHEMA = json.loads(Path(__file__).with_name("release.schema.json").read_text())


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique_keys(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "duplicate JSON field")
    return result


def validate(data, schema=SCHEMA):
    """Enforce the flat schema subset used here, plus cross-field constraints."""
    require(type(data) is dict and set(data) == set(schema["required"]), "invalid fields")
    for key, rule in schema["properties"].items():
        value = data[key]
        expected = {"integer": int, "string": str}[rule["type"]]
        require(type(value) is expected, f"invalid type for {key}")
        if "const" in rule:
            require(value == rule["const"], f"unexpected {key}")
        if "minimum" in rule:
            require(value >= rule["minimum"], f"invalid {key}")
        if "pattern" in rule:
            require(len(value) <= rule["maxLength"] and re.fullmatch(rule["pattern"], value),
                    f"invalid {key}")
    require(data["version"] == f"v0.{data['release_run']}.{data['release_attempt']}",
            "release version mismatch")


def check_ci(run, env):
    expected = {
        "name": "CI", "path": ".github/workflows/ci.yml", "event": "push",
        "head_branch": "main", "status": "completed", "conclusion": "success",
        "id": int(env["CI_ID"]), "run_attempt": int(env["CI_ATTEMPT"]),
        "head_sha": env["COMMIT"],
    }
    require(re.fullmatch("[0-9a-f]{40}", env["COMMIT"]), "invalid commit")
    require(all(run.get(k) == v for k, v in expected.items()), "CI run mismatch")
    for field in ("repository", "head_repository"):
        require(run[field]["full_name"] == REPO, "foreign repository")



CI_CHECKS = {"Infrastructure validation", "ML validation", "API validation",
             "Data validation", "PostgreSQL integration tests", "scan"}


def check_pipeline(payload, env, checks=CI_CHECKS):
    """Authenticate successful dependencies while this same workflow is running."""
    run = payload["run"]
    require(run.get("status") == "in_progress" and run.get("conclusion") is None,
            "publisher must belong to the active workflow")
    require(env["CI_ID"] == env["GITHUB_RUN_ID"] and
            env["CI_ATTEMPT"] == env["GITHUB_RUN_ATTEMPT"], "foreign pipeline attempt")
    # Reuse every completed-CI identity check without weakening its legacy API.
    check_ci(dict(run, status="completed", conclusion="success"), env)
    response = payload["jobs"]
    jobs = response["jobs"]
    require(response["total_count"] == len(jobs) and len(jobs) <= 100,
            "incomplete jobs response")
    for name in checks:
        matches = [job for job in jobs if job.get("name") == name]
        require(len(matches) == 1, "missing or ambiguous required check")
        job = matches[0]
        require(job.get("status") == "completed" and job.get("conclusion") == "success"
                and job.get("run_id") == int(env["CI_ID"])
                and job.get("head_sha") == env["COMMIT"], "required check failed or foreign")


def docker(*args):
    return subprocess.check_output(["docker", *args])


def archive_config(path, commit, image=IMAGE, verify_config=None):
    """Hash the Docker save config bytes independently of the daemon's image ID."""
    with tarfile.open(path, "r:") as archive:
        def read(name):
            member = archive.getmember(name)
            require(member.isfile(), "invalid archive member")
            return archive.extractfile(member).read()

        entries = json.loads(read("manifest.json"), object_pairs_hook=unique_keys)
        require(type(entries) is list and len(entries) == 1, "expected one image")
        entry = entries[0]
        require(entry["RepoTags"] == [f"{image}:sha-{commit}"], "unexpected image tag")
        raw = read(entry["Config"])
        config = json.loads(raw, object_pairs_hook=unique_keys)
        require(config["os"] == "linux" and config["architecture"] == "amd64",
                "unexpected platform")
        require(config["config"]["Labels"]["org.opencontainers.image.revision"] == commit,
                "unexpected revision")
        if verify_config is not None:
            verify_config(config)
        return "sha256:" + hashlib.sha256(raw).hexdigest()


def resolve(reference, config):
    raw = docker("buildx", "imagetools", "inspect", "--raw", reference)
    manifest = json.loads(raw, object_pairs_hook=unique_keys)
    require(manifest["schemaVersion"] == 2 and manifest["config"]["digest"] == config,
            "registry image differs from scanned image")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def publish(env, image=IMAGE, service="lab-api", validator=validate):
    commit, config = env["COMMIT"], env["CONFIG"]
    require(re.fullmatch("[0-9a-f]{40}", commit), "invalid commit")
    require(re.fullmatch("sha256:[0-9a-f]{64}", config), "invalid config digest")
    tag = f"{image}:sha-{commit}"
    output = docker("push", "--platform", "linux/amd64", tag)
    pushed = re.findall(rb"\bdigest: (sha256:[0-9a-f]{64}) size: [0-9]+", output)
    require(len(pushed) == 1, "missing or ambiguous push digest")
    digest = resolve(tag, config)
    require(digest == pushed[0].decode("ascii"), "SHA tag changed after push")
    run, attempt = int(env["GITHUB_RUN_ID"]), int(env["GITHUB_RUN_ATTEMPT"])
    data = {
        "schema_version": 1, "service": service, "source": REPO, "commit": commit,
        "ci_run": int(env["CI_ID"]), "ci_attempt": int(env["CI_ATTEMPT"]),
        "release_run": run, "release_attempt": attempt, "version": f"v0.{run}.{attempt}",
        "image": f"{image}@{digest}", "scan": "trivy-critical-passed",
    }
    validator(data)
    version_tag = f"{image}:{data['version']}"
    docker("buildx", "imagetools", "create", "--prefer-index=false",
           "--tag", version_tag, data["image"])
    require(resolve(version_tag, config) == digest, "promotion changed manifest digest")
    return data


def main(args):
    if len(args) == 2 and args[0] == "archive-config":
        print(archive_config(args[1], os.environ["COMMIT"]))
    elif args == ["check-ci"]:
        check_ci(json.load(sys.stdin), os.environ)
    elif args == ["check-pipeline"]:
        check_pipeline(json.load(sys.stdin), os.environ)
    elif args == ["publish"]:
        data = publish(os.environ)
        Path("release.json").write_text(json.dumps(data, indent=2) + "\n")
    elif len(args) == 2 and args[0] == "validate":
        validate(json.loads(Path(args[1]).read_text(), object_pairs_hook=unique_keys))
    else:
        raise ValueError("usage: release.py archive-config FILE | check-ci | check-pipeline | publish | validate FILE")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (ValueError, KeyError, TypeError, OSError, tarfile.TarError, subprocess.CalledProcessError):
        sys.exit("Release operation failed. Check CI identity, manifest and registry state.")
