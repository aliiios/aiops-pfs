"""Trusted-main ML image publication; never approves models or deploys workers."""

import json
import os
import re
import subprocess
import sys
import tarfile
from pathlib import Path

import release

IMAGE = "ghcr.io/aliiios/aiops-ml"
SOURCE = "https://github.com/" + release.REPO
SCHEMA = json.loads(Path(__file__).with_name("ml-release.schema.json").read_text())
CHECKS = (release.CI_CHECKS - {"scan"}) | {"ML security scan"}


def validate(data):
    release.validate(data, schema=SCHEMA)
    release.require(
        data["ci_run"] == data["release_run"]
        and data["ci_attempt"] == data["release_attempt"],
        "Foreign ML pipeline attempt",
    )


def check_pipeline(payload, env):
    release.check_pipeline(payload, env, checks=CHECKS)


def runtime(config, env):
    settings = config["config"]
    labels = settings["Labels"]
    release.require(
        config["os"] == "linux"
        and config["architecture"] == "amd64"
        and settings.get("User") == "10001:10001"
        and settings.get("Entrypoint") == ["python", "-m", "ml.src.main"]
        and settings.get("Cmd") == ["--help"]
        and settings.get("WorkingDir") == "/app"
        and set(settings.get("ExposedPorts", {})) == {"9108/tcp"}
        and labels.get("org.opencontainers.image.source") == SOURCE
        and labels.get("org.opencontainers.image.revision") == env["COMMIT"]
        and labels.get("io.aiops.build.uv-version") == env["UV_VERSION"],
        "ML runtime/source identity mismatch",
    )


def archive_config(path, env):
    return release.archive_config(
        path,
        env["COMMIT"],
        image=IMAGE,
        verify_config=lambda value: runtime(value, env),
    )


def smoke(reference, env):
    release.require(
        reference == IMAGE + ":sha-" + env["COMMIT"], "Unexpected ML smoke image"
    )
    info = json.loads(release.docker("image", "inspect", reference))[0]
    runtime(
        {
            "os": info["Os"],
            "architecture": info["Architecture"],
            "config": info["Config"],
        },
        env,
    )
    limits = (
        "--rm",
        "--pull=never",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        "--cpus=2",
        "--memory=2g",
        "--memory-swap=2g",
        "--pids-limit=128",
    )
    help_text = release.docker("run", *limits, reference, "--help")
    release.require(
        b"AIOps ML inference worker" in help_text, "Missing ML CLI contract"
    )
    script = (
        "import os,sys,signal;signal.alarm(30);sys.path.insert(0,'/app');"
        "assert os.geteuid()==os.getegid()==10001;"
        "from ml.src.main import CONFIG_DIR;"
        "from ml.src.model_registry import load_model_registry;"
        "from ml.src.config import load_baseline_config;"
        "from ml.src.forecasting import load_forecast_config;"
        "load_baseline_config(CONFIG_DIR/'baselines.json');"
        "load_forecast_config(CONFIG_DIR/'forecast.json');"
        "assert not os.environ.get('AIOPS_ML_DSN');"
        "assert not os.path.exists('/run/ml-db');"
        "assert not os.path.exists('/run/aiops-models')"
    )
    release.docker(
        "run", *limits, "--entrypoint=python", reference, "-IB", "-c", script
    )


def receipt(data, env):
    result = dict(data)
    result["source_commit"] = result.pop("commit")
    result.update(
        platform="linux/amd64",
        user="10001:10001",
        config_digest=env["CONFIG"],
        archive_sha256=env["ARCHIVE"],
        uv_version=env["UV_VERSION"],
    )
    validate(result)
    return result


def publish(env):
    # Validate operational evidence before any registry write.
    for name, field in (("ARCHIVE", "archive_sha256"), ("UV_VERSION", "uv_version")):
        rule = SCHEMA["properties"][field]
        release.require(
            len(env[name]) <= rule["maxLength"]
            and re.fullmatch(rule["pattern"], env[name]),
            "Invalid ML build evidence",
        )
    data = release.publish(
        env,
        image=IMAGE,
        service="ml-worker",
        validator=lambda value: receipt(value, env),
    )
    return receipt(data, env)


def main(args):
    if len(args) == 2 and args[0] == "smoke":
        smoke(args[1], os.environ)
    elif len(args) == 2 and args[0] == "archive-config":
        print(archive_config(args[1], os.environ))
    elif args == ["check-pipeline"]:
        check_pipeline(json.load(sys.stdin), os.environ)
    elif args == ["publish"]:
        Path("ml-release.json").write_text(
            json.dumps(publish(os.environ), indent=2) + "\n"
        )
    elif len(args) == 2 and args[0] == "validate":
        validate(
            json.loads(Path(args[1]).read_text(), object_pairs_hook=release.unique_keys)
        )
    else:
        raise ValueError(
            "usage: ml_release.py smoke IMAGE | archive-config FILE | check-pipeline | publish | validate FILE"
        )


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (
        ValueError,
        KeyError,
        TypeError,
        OSError,
        tarfile.TarError,
        subprocess.CalledProcessError,
    ):
        sys.exit(
            "ML image publication failed. Check trusted CI, scanned image and registry identity."
        )
