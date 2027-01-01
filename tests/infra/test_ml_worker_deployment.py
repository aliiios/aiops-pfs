"""Offline S2 deployment/rollback contracts; no DB or live container execution."""

import copy
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from infra.ansible.files import ml_worker_release as m
from infra.ansible.files import prometheus_deploy as prom
from infra.ansible.files.render_ml_scrape import render

REPO = Path(__file__).resolve().parents[2]


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.releases = self.root / "releases"
        self.releases.mkdir()
        self.state = self.root / "state"
        self.state.mkdir()
        self.creds = self.root / "creds"
        self.creds.mkdir()
        for name, value in [
            ("ROOT", self.releases),
            ("STATE", self.state),
            ("CREDS", self.creds),
        ]:
            p = patch.object(m, name, value)
            p.start()
            self.addCleanup(p.stop)
        for name, data in [
            (
                "approval.json",
                {
                    "status": "approved_for_release",
                    "approved_by": "test fixture",
                    "evidence_ref": "test only",
                },
            ),
            ("selection.json", {}),
            ("validation.json", {}),
            ("test.json", {}),
        ]:
            (self.source / name).write_text(json.dumps(data))
        registry = {
            "status": "cloudlab_validated",
            "provenance": {
                k: m.digest(self.source / f)
                for f, k in [
                    ("approval.json", "approval_sha256"),
                    ("selection.json", "selection_sha256"),
                    ("validation.json", "validation_report_sha256"),
                    ("test.json", "test_report_sha256"),
                ]
            },
        }
        registry["provenance"].update(
            source_commit="b" * 40,
            baseline_config_sha256="d" * 64,
            forecast_config_sha256="e" * 64,
        )
        (self.source / "registry.json").write_text(json.dumps(registry))
        self.manifest = {
            "schema_version": 1,
            "status": "approved_for_deployment",
            "release_id": "test-v1",
            "approved_by": "fixture",
            "evidence_ref": "test only",
            "image": "ghcr.io/aliiios/aiops-ml@sha256:" + "a" * 64,
            "source_commit": "b" * 40,
            "registry_sha256": m.digest(self.source / "registry.json"),
            "ca_sha256": "c" * 64,
            "files_sha256": {p.name: m.digest(p) for p in self.source.iterdir()},
        }

    def prepare_approval(self):
        m.record_approval(self.manifest)

    def test_tag_unapproved_digest_namespace_and_missing_model_approval_rejected(self):
        for field, value in [
            ("image", "ghcr.io/aliiios/aiops-ml:latest"),
            ("image", "evil.example/ml@sha256:" + "a" * 64),
            ("status", "candidate"),
            ("approved_by", ""),
            ("registry_sha256", "d" * 64),
            ("release_id", "../escape"),
        ]:
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                m.approved({**self.manifest, field: value})

    def test_publish_private_immutable_bundle_and_idempotent_retry(self):
        with patch.object(m.os, "chown") as chown:
            destination = m.publish(self.source, self.manifest)
            before = {
                p.name: (p.read_bytes(), p.stat().st_mtime_ns)
                for p in destination.iterdir()
            }
            m.publish(self.source, self.manifest)
        self.assertEqual(
            before,
            {
                p.name: (p.read_bytes(), p.stat().st_mtime_ns)
                for p in destination.iterdir()
            },
        )
        self.assertEqual(destination.stat().st_mode & 0o777, 0o750)
        self.assertTrue(
            all(p.stat().st_mode & 0o777 == 0o440 for p in destination.iterdir())
        )
        self.assertTrue(all(c.args[1:] == (0, 10001) for c in chown.call_args_list))

    def test_tampered_model_bundle_or_external_symlink_rejected(self):
        (self.source / "registry.json").write_text("{}")
        with self.assertRaises(ValueError):
            m.bundle(self.source, self.manifest)
        (self.source / "registry.json").unlink()
        (self.source / "registry.json").symlink_to("/etc/passwd")
        with self.assertRaises(ValueError):
            m.bundle(self.source, self.manifest)

    def test_failed_model_durability_never_publishes_release(self):
        with (
            patch.object(m.os, "chown"),
            patch.object(m.os, "fsync", side_effect=OSError("disk failure")),
        ):
            with self.assertRaises(OSError):
                m.publish(self.source, self.manifest)
        self.assertFalse((self.releases / "test-v1").exists())

    def test_registry_approval_provenance_is_checked_before_pickle_loading(self):
        value = json.loads((self.source / "registry.json").read_text())
        value["provenance"]["approval_sha256"] = "d" * 64
        (self.source / "registry.json").write_text(json.dumps(value))
        self.manifest["registry_sha256"] = m.digest(self.source / "registry.json")
        self.manifest["files_sha256"]["registry.json"] = self.manifest[
            "registry_sha256"
        ]
        with self.assertRaisesRegex(ValueError, "approval hash"):
            m.bundle(self.source, self.manifest)

    def test_passfile_restricts_identity_permissions_and_CA_without_logging_password(
        self,
    ):
        from types import SimpleNamespace

        ca = self.creds / "ca.crt"
        ca.write_text("public CA fixture")
        ca.chmod(0o444)
        pg = self.creds / "pgpass"
        pg.write_text("10.10.1.1:5432:aiops:aiops_ml_svc:test\\:password\n")
        pg.chmod(0o400)
        manifest = {**self.manifest, "ca_sha256": m.digest(ca)}
        real = Path.stat

        def ownership(path, *args, **kwargs):
            s = real(path, *args, **kwargs)
            if path in (ca, pg):
                return SimpleNamespace(
                    st_uid=0 if path == ca else 10001, st_mode=s.st_mode
                )
            return s

        with patch.object(Path, "stat", ownership):
            m.credentials(manifest)
            pg.chmod(0o600)
            pg.write_text("10.10.1.1:5432:aiops:aiops_admin:test\n")
            pg.chmod(0o400)
            with self.assertRaises(ValueError):
                m.credentials(manifest)
            pg.chmod(0o600)
            pg.write_text("*:5432:aiops:aiops_ml_svc:test\n")
            pg.chmod(0o400)
            with self.assertRaises(ValueError):
                m.credentials(manifest)
            pg.chmod(0o600)
            pg.write_text("10.10.1.1:5432:aiops:aiops_ml_svc:test\n")
            pg.chmod(0o640)
            with self.assertRaises(ValueError):
                m.credentials(manifest)

    def test_env_contains_digest_and_immutable_path_only(self):
        text = m.env(self.manifest)
        self.assertEqual(text.count("\n"), 2)
        self.assertNotIn("password", text.lower())
        self.assertIn(str(self.releases / "test-v1"), text)

    def test_image_check_uses_real_M3_loader_without_network_or_credentials(self):
        info = {
            "RepoDigests": [self.manifest["image"]],
            "Config": {
                "User": "10001:10001",
                "Entrypoint": ["python", "-m", "ml.src.main"],
                "Labels": {
                    "org.opencontainers.image.source": "https://github.com/aliiios/aiops-pfs",
                    "org.opencontainers.image.revision": "b" * 40,
                },
            },
        }

        def command(*args, **kwargs):
            if args[:3] == ("docker", "image", "inspect"):
                return json.dumps([info])
            return "{}"

        with patch.object(m, "command", side_effect=command) as c:
            m.image_check(self.manifest, self.source)
        invocation = next(
            c.args for c in c.call_args_list if c.args[:2] == ("docker", "run")
        )
        self.assertIn("--network=none", invocation)
        self.assertIn("--user=10001:10001", invocation)
        self.assertIn("build_runtime_engine", invocation[-1])
        self.assertNotIn("/run/ml-db", " ".join(invocation))

    def test_foreign_or_untracked_canonical_worker_is_never_adopted_or_duplicated(self):
        for name in ("aiops-ml-worker-1", "aiops-ml-s2-ml-worker-1"):

            def command(*args, **kwargs):
                if args[:2] == ("docker", "ps"):
                    return name
                return "[{}]"

            with (
                self.subTest(name=name),
                patch.object(m, "command", side_effect=command),
                self.assertRaises(ValueError),
            ):
                m.quiescent()

    def test_runtime_requires_actual_nonroot_container_and_effective_cgroup_caps(self):
        proc = self.root / "proc"
        (proc / "123").mkdir(parents=True)
        (proc / "123/cgroup").write_text("0::/worker\n")
        cg = self.root / "cg"
        (cg / "worker").mkdir(parents=True)
        for name, value in [
            ("cpu.max", "200000 100000"),
            ("memory.max", "2147483648"),
            ("memory.swap.max", "0"),
            ("pids.max", "128"),
        ]:
            (cg / "worker" / name).write_text(value)
        info = {
            "State": {"Running": True, "Pid": 123},
            "Config": {"Image": self.manifest["image"], "User": "10001:10001"},
            "HostConfig": {
                "ReadonlyRootfs": True,
                "NetworkMode": "host",
                "NanoCpus": 2000000000,
                "Memory": 2147483648,
                "MemorySwap": 2147483648,
                "PidsLimit": 128,
                "CapDrop": ["ALL"],
                "SecurityOpt": ["no-new-privileges:true"],
            },
            "Mounts": [
                {"Type": "bind", "RW": False, "Source": str(src), "Destination": dst}
                for src, dst in [
                    (self.releases / "test-v1", "/run/aiops-models"),
                    (self.creds / "ca.crt", "/run/ml-db/ca.crt"),
                    (self.creds / "pgpass", "/run/ml-db/pgpass"),
                ]
            ],
        }
        with patch.object(m, "command", return_value=json.dumps([info])):
            m.runtime_contract(self.manifest, cg, proc)
            (cg / "worker/memory.max").write_text("max")
            with self.assertRaises(ValueError):
                m.runtime_contract(self.manifest, cg, proc)
        info["Config"]["User"] = "0:0"
        with patch.object(m, "command", return_value=json.dumps([info])):
            with self.assertRaises(ValueError):
                m.runtime_contract(self.manifest, cg, proc)

    def test_failed_activation_restores_old_bundle_and_keeps_no_false_success(self):
        self.prepare_approval()
        old = {**self.manifest, "release_id": "old"}
        m.atomic(self.state / "active.json", old)
        with (
            patch.object(m, "quiescent"),
            patch.object(m, "bundle"),
            patch.object(m, "credentials"),
            patch.object(m, "image_check"),
            patch.object(m, "command", return_value=""),
            patch.object(
                m, "wait_smoke", side_effect=[ValueError("freshness failed"), None]
            ),
        ):
            with self.assertRaises(ValueError):
                m.apply(self.manifest)
        self.assertEqual(m.read(self.state / "active.json"), old)
        self.assertFalse((self.state / "pending.json").exists())
        self.assertNotIn("confirmed.json", [p.name for p in self.state.iterdir()])

    def test_deadman_is_armed_before_worker_stop_and_commit_before_disarm(self):
        self.prepare_approval()
        calls = []

        def command(*args, **kwargs):
            calls.append(args)
            if args[:2] == ("systemctl", "stop") and args[2].startswith(
                "aiops-ml-rollback-"
            ):
                self.assertTrue((self.state / "confirmed.json").exists())
                self.assertFalse((self.state / "pending.json").exists())
            return ""

        with (
            patch.object(m, "quiescent"),
            patch.object(m, "bundle"),
            patch.object(m, "credentials"),
            patch.object(m, "image_check"),
            patch.object(m, "wait_smoke"),
            patch.object(m, "command", side_effect=command),
        ):
            m.apply(self.manifest)
        armed = next(i for i, c in enumerate(calls) if c[0] == "systemd-run")
        stop = next(
            i for i, c in enumerate(calls) if c[:3] == ("systemctl", "stop", m.UNIT)
        )
        self.assertLess(armed, stop)
        self.assertTrue((self.state / "confirmed.json").exists())
        self.assertFalse((self.state / "pending.json").exists())

    def test_interruption_after_confirm_before_pending_removal_is_noop_recovery(self):
        self.prepare_approval()
        unlink = Path.unlink

        def fail(path, *args, **kwargs):
            if path == self.state / "pending.json":
                raise InterruptedError()
            return unlink(path, *args, **kwargs)

        with (
            patch.object(m, "quiescent"),
            patch.object(m, "bundle"),
            patch.object(m, "credentials"),
            patch.object(m, "image_check"),
            patch.object(m, "wait_smoke"),
            patch.object(m, "command", return_value=""),
            patch.object(Path, "unlink", fail),
        ):
            with self.assertRaises(InterruptedError):
                m.apply(self.manifest)
        pending = m.read(self.state / "pending.json")
        active = (self.state / "active.json").read_bytes()
        with patch.object(m, "command") as c:
            m.restore(pending)
        c.assert_not_called()
        self.assertEqual((self.state / "active.json").read_bytes(), active)

    def test_boot_recovery_reverts_config_without_starting_an_unconfirmed_worker(self):
        old = {**self.manifest, "release_id": "old"}
        pending = {
            "previous": old,
            "candidate": self.manifest,
            "token": "boot-test",
            "previous_history": None,
        }
        m.atomic(self.state / "pending.json", pending)
        with (
            patch.object(m, "bundle"),
            patch.object(m, "credentials"),
            patch.object(m, "command", return_value="") as c,
        ):
            m.restore(pending, boot=True)
        self.assertEqual(m.read(self.state / "active.json"), old)
        self.assertFalse(
            any(x.args[:2] == ("systemctl", "start") for x in c.call_args_list)
        )
        self.assertFalse(
            any(x.args[:2] == ("systemctl", "stop") for x in c.call_args_list)
        )

    def test_boot_recovery_starts_before_transaction_lock_to_avoid_deadlock(self):
        import fcntl
        import sys
        from types import SimpleNamespace

        self.prepare_approval()
        manifest = self.root / "deployment.json"
        manifest.write_text(json.dumps(self.manifest))
        actual_stat = Path.stat

        def root_state(path, *args, **kwargs):
            value = actual_stat(path, *args, **kwargs)
            if path == self.state:
                return SimpleNamespace(st_uid=0, st_mode=0o40700)
            return value

        def start_boot(*args, **kwargs):
            self.assertEqual(
                args, ("systemctl", "start", "aiops-ml-boot-recovery.service")
            )
            with (self.state / "lock").open("a") as fd:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

        def transaction(manifest):
            with (self.state / "lock").open("a") as fd:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

        argv = [
            "release",
            "apply",
            "--manifest",
            str(manifest),
            "--manifest-sha256",
            m.digest(manifest),
        ]
        with (
            patch.object(sys, "argv", argv),
            patch.object(m.os, "geteuid", return_value=0),
            patch.object(m.socket, "gethostname", return_value="node1"),
            patch.object(Path, "stat", root_state),
            patch.object(m, "SCENARIO", self.root / "scenario.lock"),
            patch.object(m, "command", side_effect=start_boot),
            patch.object(m, "apply", side_effect=transaction),
        ):
            m.main()

    def test_failed_recovery_retains_pending(self):
        pending = {
            "previous": self.manifest,
            "candidate": self.manifest,
            "token": "test",
        }
        m.atomic(self.state / "pending.json", pending)
        with patch.object(m, "command", side_effect=RuntimeError("unavailable")):
            with self.assertRaises(RuntimeError):
                m.restore(pending)
        self.assertTrue((self.state / "pending.json").exists())


class ConfigurationTests(unittest.TestCase):
    def test_nonroot_readonly_credentials_models_limits_and_fixed_TLS_role(self):
        model = yaml.safe_load((REPO / "infra/compose.ml.yml").read_text())
        service = model["services"]["worker"]
        self.assertEqual(service["user"], "10001:10001")
        self.assertTrue(service["read_only"])
        self.assertEqual(service["cpus"], 2.0)
        self.assertEqual(service["mem_limit"], "2g")
        self.assertEqual(service["memswap_limit"], "2g")
        self.assertEqual(service["network_mode"], "host")
        self.assertEqual(service["restart"], "no")
        self.assertNotIn("ports", service)
        self.assertNotIn("privileged", service)
        self.assertTrue(
            all(
                v["read_only"] and not v["bind"]["create_host_path"]
                for v in service["volumes"]
            )
        )
        dsn = service["environment"]["AIOPS_ML_DSN"]
        self.assertIn("sslmode=verify-full", dsn)
        self.assertIn("aiops_ml_svc@10.10.1.1", dsn)
        self.assertNotIn("password=", dsn)
        self.assertIn("--model-registry", service["command"])
        self.assertNotIn("--provisional", service["command"])

    def test_single_canonical_M3_configuration_and_gated_known_source_adoption(self):
        import hashlib
        from jinja2 import Environment, StrictUndefined
        from types import SimpleNamespace

        self.assertFalse((REPO / "infra/compose.ml-worker.yml").exists())
        self.assertFalse((REPO / "infra/ansible/prepare-ml-worker.yml").exists())
        compose = yaml.safe_load((REPO / "infra/compose.ml.yml").read_text())
        self.assertEqual(compose["name"], "aiops-ml")
        self.assertEqual(set(compose["services"]), {"worker"})
        unit = (REPO / "infra/systemd/aiops-ml-worker.service").read_text()
        self.assertIn("-f /srv/aiops/ml/compose.ml.yml", unit)
        self.assertIn("--exit-code-from worker worker", unit)
        play = yaml.safe_load((REPO / "infra/ansible/deploy-ml.yml").read_text())[0]
        task = next(
            t
            for t in play["tasks"]
            if t["name"].startswith("Require explicit known-source adoption")
        )
        condition = task["ansible.builtin.assert"]["that"][1]
        env = Environment(undefined=StrictUndefined)
        env.filters["bool"] = bool
        env.filters["hash"] = lambda value, algorithm: hashlib.new(
            algorithm, value.encode()
        ).hexdigest()
        env.globals["lookup"] = lambda plugin, path, **kwargs: Path(path).read_text()
        test = env.compile_expression(condition)
        command = next(
            t
            for t in play["tasks"]
            if t["name"].startswith("Reject running ML containers")
        )["ansible.builtin.command"]["argv"][-1]
        rendered = env.from_string(command).render()
        compile(rendered, "<staging-worker-check>", "exec")
        self.assertIn("{{.Names}}", rendered)
        known = "d4a320cb6a491a42df2169e986c5863e9489af7f939322c01c17e0c9cc62742a"
        for exists, actual, approve, pin, accepted in [
            (False, "", False, "", True),
            (True, known, False, known, False),
            (True, known, True, known, True),
            (True, "f" * 64, True, "f" * 64, False),
            (True, known, True, "e" * 64, False),
        ]:
            with self.subTest(actual=actual, approve=approve):
                result = test(
                    ml_existing_compose=SimpleNamespace(
                        stat=SimpleNamespace(exists=exists, checksum=actual)
                    ),
                    ml_adopt_staged_config=approve,
                    ml_existing_compose_sha256=pin,
                    playbook_dir=str(REPO / "infra/ansible"),
                )
                self.assertEqual(result, accepted)
        copy = next(
            t
            for t in play["tasks"]
            if t["name"].startswith("Stage the single canonical Compose")
        )
        self.assertTrue(copy["ansible.builtin.copy"]["backup"])

    def test_optional_scrape_preserves_all_jobs_and_rules(self):
        base = yaml.safe_load(
            (REPO / "monitoring/prometheus/prometheus.yml").read_text()
        )
        original = copy.deepcopy(base)
        job = yaml.safe_load((REPO / "monitoring/ml-worker/scrape.yml").read_text())
        candidate = render(base, job)
        self.assertEqual(base, original)
        self.assertEqual(candidate["scrape_configs"][:-1], base["scrape_configs"])
        self.assertEqual(candidate["rule_files"], base["rule_files"])
        self.assertEqual(candidate["alerting"], base["alerting"])
        self.assertEqual(job["scrape_interval"], "15s")
        self.assertEqual(job["static_configs"][0]["targets"], ["10.10.1.2:9108"])
        with self.assertRaises(ValueError):
            render(candidate, job)

    def test_acl_only_restricts_private_metrics_and_worker_boot_depends_on_it(self):
        policy = (REPO / "monitoring/ml-worker/metrics.nft").read_text()
        self.assertIn("ip saddr != 10.10.1.1 drop", policy)
        self.assertIn('iifname "lo"', policy)
        self.assertNotIn("flush ruleset", policy)
        self.assertNotIn("5432", policy)
        self.assertNotIn("dport 22", policy)
        unit = (REPO / "infra/systemd/aiops-ml-worker.service").read_text()
        self.assertIn(
            "Requires=docker.service aiops-ml-metrics-acl.service aiops-ml-boot-recovery.service",
            unit,
        )
        self.assertIn("Restart=always", unit)
        self.assertIn("StartLimitBurst=3", unit)

    def test_rendered_real_config_requires_exact_thirteen_target_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            live = Path(tmp)
            root = live / prom.PROM
            root.mkdir(parents=True)
            (root / prom.HEALTH).parent.mkdir()
            (root / prom.HEALTH).touch()
            base = yaml.safe_load(
                (REPO / "monitoring/prometheus/prometheus.yml").read_text()
            )
            job = yaml.safe_load((REPO / "monitoring/ml-worker/scrape.yml").read_text())
            (root / prom.CONFIG).write_text(
                yaml.safe_dump(render(base, job), sort_keys=False)
            )
            groups = [
                {
                    "name": name,
                    "rules": [
                        {"name": "aiops:" + n, "type": "recording", "health": "ok"}
                        for n in names
                    ],
                }
                for name, names in prom.RECORDINGS.items()
            ]
            groups += [
                {
                    "name": "aiops-health",
                    "rules": [
                        {"name": "aiops:" + n, "type": "recording", "health": "ok"}
                        for n in prom.HEALTH_RECORDINGS
                    ],
                },
                {
                    "name": "aiops-incidents",
                    "rules": [
                        {"name": n, "type": "alerting", "health": "ok"}
                        for n in prom.ALERTS
                    ],
                },
            ]
            targets = [
                {"labels": {"job": job, "instance": instance}}
                for job, instance in prom.BASE_TARGETS
                | {prom.API_TARGET, prom.ETL_TARGET, prom.ML_TARGET}
            ]

            def api(endpoint):
                return (
                    {"groups": groups}
                    if endpoint == "rules"
                    else {
                        "activeAlertmanagers": [
                            {"url": "http://alertmanager:9093/api/v2/alerts"}
                        ]
                    }
                )

            with (
                patch.object(prom, "LIVE", live),
                patch.object(prom, "api", side_effect=api),
                patch.object(prom, "targets", return_value=targets),
            ):
                self.assertTrue(prom.ml_configured())
                self.assertTrue(prom.etl_configured())
                self.assertEqual(len(targets), 13)
                self.assertTrue(prom.layout_ok(True))
                targets.pop()
                self.assertFalse(prom.layout_ok(True))

    def test_new_ml_target_cannot_be_missing_down_or_stale_on_first_activation(self):
        from datetime import datetime, timezone

        stamp = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()
        with (
            patch.object(prom, "ml_configured", return_value=True),
            patch.object(prom, "etl_configured", return_value=False),
            patch.object(prom, "healthy_scrapes") as healthy,
            patch.object(prom.time, "time", return_value=1000),
        ):
            for snapshots in ({}, {prom.ML_TARGET: ""}):
                healthy.return_value = snapshots
                self.assertFalse(prom.scrapes_ok({}, False))
                self.assertFalse(prom.ml_scrape_fresh(950))
            for value in (stamp(0), stamp(930), stamp(950), stamp(1001), "invalid"):
                healthy.return_value = {prom.ML_TARGET: value}
                self.assertFalse(prom.ml_scrape_fresh(950))
            healthy.return_value = {prom.ML_TARGET: stamp(990)}
            self.assertTrue(prom.ml_scrape_fresh(950))
            self.assertTrue(prom.scrapes_ok({}, False))

    def test_legacy_restore_retires_optional_ml_target_without_weakening_other_checks(
        self,
    ):
        with (
            patch.object(prom, "ml_configured", return_value=False),
            patch.object(prom, "etl_configured", return_value=False),
            patch.object(
                prom, "healthy_scrapes", return_value={("app", "10.10.1.3:8081"): "new"}
            ),
        ):
            self.assertTrue(prom.ml_scrape_fresh(None))
            self.assertTrue(
                prom.scrapes_ok(
                    {prom.ML_TARGET: "old", ("app", "10.10.1.3:8081"): "old"}, False
                )
            )
            self.assertFalse(prom.scrapes_ok({("node", "missing"): "old"}, False))

    def test_actual_compose_model(self):
        import os

        env = {
            **os.environ,
            "AIOPS_ML_IMAGE": "ghcr.io/aliiios/aiops-ml@sha256:" + "a" * 64,
            "AIOPS_ML_RELEASE_DIR": "/srv/aiops/ml/releases/test-v1",
        }
        model = json.loads(
            subprocess.check_output(
                [
                    "docker",
                    "compose",
                    "--env-file",
                    "/dev/null",
                    "-f",
                    str(REPO / "infra/compose.ml.yml"),
                    "config",
                    "--format",
                    "json",
                ],
                text=True,
                env=env,
            )
        )
        service = model["services"]["worker"]
        self.assertEqual(int(service["mem_limit"]), 2147483648)
        self.assertEqual(service["network_mode"], "host")
        self.assertEqual(service["user"], "10001:10001")
