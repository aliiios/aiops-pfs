"""Exercise file transactions with no Docker daemon, network or real signals."""
import io
import json
from datetime import datetime, timezone
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import call, patch

from infra.ansible.files import prometheus_deploy as d


def stamp(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


ETL_JOB = '''
  - job_name: etl
    scrape_interval: 15s
    static_configs:
      - targets: ["etl:9108"]
        labels:
          target_id: s1.etl
          service_id: etl
'''


class DeploymentTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.stage = base / "candidate"
        self.live = base / "live"
        self.backups = base / "backups"
        self.backups.mkdir()
        self.stub("LIVE", self.live)
        self.stub("BACKUPS", self.backups)
        for path in [d.COMPOSE, d.BLACKBOX]:
            d.install(path, self.stage / path)
        shutil.copytree(d.PROM, self.stage / d.PROM)
        d.install(Path("alerts/rules/incidents.yml"), self.stage / d.PROM / d.INCIDENTS)
        shutil.copytree(self.stage, self.live)
        self.config = self.live / d.PROM / d.CONFIG
        self.rules = self.live / d.PROM / d.INCIDENTS
        self.config.write_text("previous config")
        self.rules.unlink()
        self.image = "prom/prometheus:test"
        self.validate = self.stub("validate", return_value=self.image)
        self.compose = self.stub("compose", return_value="existing")
        self.run = self.stub("run", return_value=json.dumps({
            "running": True, "image": self.image,
            "mounts": [{"Type": "bind", "Destination": "/etc/prometheus", "RW": False,
                        "Source": str(self.live / d.PROM)},
                       {"Type": "volume", "Destination": "/prometheus", "RW": True, "Name": "aiops-s1_prometheus_data"}],
        }))
        self.api = self.stub("api", return_value={
            "config.auto-reload": "false",
            "config.file": "/etc/prometheus/prometheus.yml",
        })
        self.stub("ready", return_value=True)
        self.layout = self.stub("layout_ok", return_value=True)
        self.metrics = self.stub("reload_metrics", return_value=(1, 100))
        self.original_healthy = d.healthy_scrapes
        self.original_scrapes = d.scrapes_ok
        self.original_fresh = d.etl_scrape_fresh
        self.healthy = self.stub("healthy_scrapes", return_value={})
        self.scrapes = self.stub("scrapes_ok", return_value=True)
        self.fresh = self.stub("etl_scrape_fresh", return_value=True)
        self.reload = self.stub("reload_config")

    def stub(self, name, *args, **kwargs):
        mock = patch.object(d, name, *args, **kwargs)
        self.addCleanup(mock.stop)
        return mock.start()

    def test_apply_idempotence_and_explicit_restore(self):
        d.deploy(self.stage, "")
        self.assertEqual(self.rules.read_bytes(), Path("alerts/rules/incidents.yml").read_bytes())
        self.assertEqual(self.config.read_bytes(), (d.PROM / d.CONFIG).read_bytes())
        d.deploy(self.stage, "")
        self.reload.assert_called_once_with("existing", True)
        snapshot, = self.backups.iterdir()
        d.deploy(self.stage, snapshot.name)
        self.assertEqual(self.config.read_text(), "previous config")
        self.assertFalse(self.rules.exists())
        self.reload.assert_called_with("existing", False)
        self.assertTrue(all(c.args[1] == "ps" for c in self.compose.call_args_list))

    def test_failed_reload_restores_baseline(self):
        self.reload.side_effect = [RuntimeError("rejected"), None]
        with self.assertRaisesRegex(RuntimeError, "rejected"):
            d.deploy(self.stage, "")
        self.assertEqual(self.config.read_text(), "previous config")
        self.assertFalse(self.rules.exists())
        self.assertEqual(self.reload.call_args_list, [call("existing", True), call("existing", False)])

    def test_previous_incidents_preserved_on_rollback(self):
        self.rules.write_text("previous rules")
        self.reload.side_effect = [RuntimeError("timeout"), None]
        with self.assertRaises(RuntimeError):
            d.deploy(self.stage, "")
        self.assertEqual(self.rules.read_text(), "previous rules")
        self.reload.assert_called_with("existing", True)

    def test_health_upgrade_failure_restores_legacy_layout(self):
        health = self.live / d.PROM / d.HEALTH
        health.unlink()
        self.rules.write_text("previous M4 rules")
        self.reload.side_effect = [RuntimeError("rejected"), None]
        with self.assertRaisesRegex(RuntimeError, "rejected"):
            d.deploy(self.stage, "")
        self.assertFalse(health.exists())
        self.assertEqual(self.rules.read_text(), "previous M4 rules")
        self.assertEqual(self.config.read_text(), "previous config")

    def test_health_upgrade_and_explicit_legacy_restore(self):
        health = self.live / d.PROM / d.HEALTH
        health.unlink()
        d.deploy(self.stage, "")
        self.assertTrue(health.exists())
        snapshot, = self.backups.iterdir()
        d.deploy(self.stage, snapshot.name)
        self.assertFalse(health.exists())

    def test_invalid_candidate_never_activates(self):
        self.validate.side_effect = RuntimeError("invalid")
        with self.assertRaisesRegex(RuntimeError, "invalid"):
            d.deploy(self.stage, "")
        self.assertEqual(self.config.read_text(), "previous config")
        self.reload.assert_not_called()
        self.compose.assert_not_called()

    def test_failed_prior_reload_blocks_apply_but_allows_restore(self):
        d.deploy(self.stage, "")
        backup, = self.backups.iterdir()
        self.metrics.return_value = (0, 100)
        with self.assertRaisesRegex(RuntimeError, "unhealthy Prometheus"):
            d.deploy(self.stage, "")
        self.reload.assert_called_once()
        d.deploy(self.stage, backup.name)
        self.reload.assert_called_with("existing", False)

    def test_unchanged_disk_with_retained_baseline_is_not_success(self):
        d.deploy(self.stage, "")
        self.layout.return_value = False
        with self.assertRaisesRegex(RuntimeError, "runtime unhealthy"):
            d.deploy(self.stage, "")
        self.reload.assert_called_once()

    def test_unexpected_rules_block_update(self):
        self.rules.with_name("unknown.yml").touch()
        with self.assertRaisesRegex(RuntimeError, "drift"):
            d.deploy(self.stage, "")
        self.reload.assert_not_called()

    def check_bootstrap(self):
        shutil.rmtree(self.live)
        self.compose.return_value = ""
        d.deploy(self.stage, "")
        self.compose.assert_called_with(self.live, "up", "-d", "--no-recreate", "--pull", "never")
        self.assertTrue(self.rules.exists())
        self.reload.assert_not_called()

    def test_initial_start_only(self):
        self.check_bootstrap()

    def test_restore_outside_backup_directory_rejected(self):
        with self.assertRaises(ValueError):
            d.deploy(self.stage, "../snapshot-other")
        self.validate.assert_not_called()

    def test_auto_reload_blocks_partial_activation(self):
        self.api.return_value["config.auto-reload"] = "true"
        with self.assertRaisesRegex(RuntimeError, "manual reload"):
            d.deploy(self.stage, "")
        self.reload.assert_not_called()
        self.assertFalse(self.rules.exists())

    def test_mid_copy_error_restores_original_config(self):
        install = d.install

        def fail_incident_copy(source, dest):
            if dest == self.rules:
                self.assertEqual(self.config.read_bytes(), (d.PROM / d.CONFIG).read_bytes())
                raise OSError("write failed")
            install(source, dest)

        self.stub("install", side_effect=fail_incident_copy)
        with self.assertRaisesRegex(OSError, "write failed"):
            d.deploy(self.stage, "")
        self.assertEqual(self.config.read_text(), "previous config")
        self.assertFalse(self.rules.exists())
        self.assertFalse((self.backups / "pending").exists())

    def test_interrupt_blocks_apply_until_explicit_recovery(self):
        install = d.install

        def interrupt(source, dest):
            if dest == self.rules:
                raise KeyboardInterrupt
            install(source, dest)

        with patch.object(d, "install", side_effect=interrupt):
            with self.assertRaises(KeyboardInterrupt):
                d.deploy(self.stage, "")
        marker = self.backups / "pending"
        self.assertTrue(marker.exists())
        with self.assertRaisesRegex(RuntimeError, "Interrupted"):
            d.deploy(self.stage, "")
        d.deploy(self.stage, marker.read_text())
        self.assertFalse(marker.exists())
        self.assertEqual(self.config.read_text(), "previous config")
        self.reload.assert_called_once_with("existing", False)

    def test_failed_rollback_retains_recovery_pointer(self):
        self.reload.side_effect = [RuntimeError("activation"), RuntimeError("recovery")]
        with self.assertRaisesRegex(RuntimeError, "recovery"):
            d.deploy(self.stage, "")
        marker = self.backups / "pending"
        self.reload.side_effect = None
        d.deploy(self.stage, marker.read_text())
        self.assertFalse(marker.exists())

    def test_tampered_snapshot_rejected(self):
        d.deploy(self.stage, "")
        snapshot, = self.backups.iterdir()
        (snapshot / d.PROM / d.CONFIG).write_text("changed")
        with self.assertRaisesRegex(RuntimeError, "Snapshot contents"):
            d.deploy(self.stage, snapshot.name)
        self.reload.assert_called_once()

    def test_lock_rejects_concurrent_update(self):
        with (self.backups / ".lock").open("a") as lock:
            d.fcntl.flock(lock, d.fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError):
                d.main("apply", str(self.stage), "")
        self.validate.assert_not_called()

    def test_wrong_volume_prevents_any_install(self):
        self.run.return_value = self.run.return_value.replace("aiops-s1_prometheus_data", "other")
        with self.assertRaisesRegex(RuntimeError, "data volume"):
            d.deploy(self.stage, "")
        self.assertEqual(self.config.read_text(), "previous config")
        self.reload.assert_not_called()

    @patch.object(d.time, "sleep")
    def test_failed_scrapes_roll_back_update(self, sleep):
        self.scrapes.side_effect = lambda previous, expect_m4: not expect_m4
        with self.assertRaisesRegex(RuntimeError, "timed out"):
            d.deploy(self.stage, "")
        self.assertFalse(self.rules.exists())
        self.assertEqual(self.reload.call_args_list, [call("existing", True), call("existing", False)])

    def test_file_and_nested_mounts_block_changes(self):
        info = json.loads(self.run.return_value)
        root, data = info["mounts"]
        for mounts in [
            [dict(root, Destination="/etc/prometheus/prometheus.yml")],
            [root, dict(root, Destination="/etc/prometheus/rules")],
            [root, dict(root, Destination="/etc/prometheus/rules/incidents.yml")],
            [root, dict(root, Destination="/etc/prometheus/prometheus.yml")],
            [dict(root, Type="volume")], [dict(root, RW=True)],
            [dict(root, Source=str(self.config))],
        ]:
            with self.subTest(mounts=mounts):
                self.run.return_value = json.dumps(dict(info, mounts=[data, *mounts]))
                with self.assertRaisesRegex(RuntimeError, "directory bind"):
                    d.deploy(self.stage, "")
                self.reload.assert_not_called()
                self.assertEqual(self.config.read_text(), "previous config")

    def test_directory_retained_during_atomic_replacement(self):
        directory = self.config.parent.stat().st_ino
        with self.config.open() as old:
            d.deploy(self.stage, "")
            self.assertEqual(old.read(), "previous config")
            self.assertEqual(self.config.parent.stat().st_ino, directory)
            self.assertEqual(self.config.read_bytes(), (d.PROM / d.CONFIG).read_bytes())

    def test_live_validation_before_each_signal_including_rollback(self):
        steps = []
        self.validate.side_effect = lambda root, m4: steps.append(("check", root, m4)) or self.image

        def signal(container, m4):
            steps.append(("signal", m4))
            if m4:
                raise RuntimeError("reject")

        self.reload.side_effect = signal
        with self.assertRaisesRegex(RuntimeError, "reject"):
            d.deploy(self.stage, "")
        backup, = self.backups.iterdir()
        self.assertEqual(steps, [
            ("check", self.stage, True), ("check", backup, False),
            ("check", self.live, True), ("signal", True),
            ("check", backup, False), ("check", self.live, False), ("signal", False),
        ])
        self.scrapes.assert_called_once_with({}, False)

    def test_invalid_installed_candidate_never_signalled(self):
        def check(root, m4):
            if m4 and root == self.live:
                raise RuntimeError("invalid live files")
            return self.image

        self.validate.side_effect = check
        with self.assertRaisesRegex(RuntimeError, "invalid live files"):
            d.deploy(self.stage, "")
        self.reload.assert_called_once_with("existing", False)

    def test_failed_snapshot_revalidation_retains_marker(self):
        self.reload.side_effect = RuntimeError("failed reload")
        self.validate.side_effect = [self.image] * 3 + [RuntimeError("invalid backup")]
        with self.assertRaisesRegex(RuntimeError, "invalid backup"):
            d.deploy(self.stage, "")
        self.reload.assert_called_once_with("existing", True)
        self.assertTrue((self.backups / "pending").exists())

    @patch.object(d.time, "sleep")
    def test_failed_recovery_scrapes_keep_marker_until_explicit_restore(self, sleep):
        self.scrapes.return_value = False
        with self.assertRaisesRegex(RuntimeError, "timed out"):
            d.deploy(self.stage, "")
        marker = self.backups / "pending"
        name = marker.read_text()
        with self.assertRaisesRegex(RuntimeError, "timed out"):
            d.deploy(self.stage, name)
        self.assertEqual(marker.read_text(), name)
        self.scrapes.return_value = True
        d.deploy(self.stage, name)
        self.assertFalse(marker.exists())
        self.scrapes.assert_called_with({}, False)

    def test_explicit_restore_reloads_even_if_identical(self):
        d.deploy(self.stage, "")
        backup, = self.backups.iterdir()
        d.deploy(self.stage, backup.name)
        self.reload.reset_mock()
        d.deploy(self.stage, backup.name)
        self.validate.assert_called_with(self.live, False)
        self.reload.assert_called_once_with("existing", False)
        self.scrapes.assert_called_with({}, False)

    def test_bootstrap_before_m4_exists(self):
        self.scrapes.return_value = False
        self.check_bootstrap()

    def configure_etl(self, state):
        candidate = self.stage / d.PROM / d.CONFIG
        config = (d.PROM / d.CONFIG).read_text()
        candidate.write_text(config if "  - job_name: etl\n" in config else config + ETL_JOB)
        self.healthy.side_effect = self.original_healthy
        self.scrapes.side_effect = self.original_scrapes
        self.fresh.side_effect = self.original_fresh
        self.reload.return_value = 950
        counter = 0

        def api(path):
            nonlocal counter
            if path.startswith("targets"):
                counter += 1
                active = [{"labels": {"job": "aiops-api", "instance": "aiops-api:8000"},
                           "health": "up", "lastScrape": stamp(970 + counter / 1000)}]
                if d.etl_configured() and state != "missing":
                    active.append({"labels": {"job": "etl", "instance": "etl:9108"},
                                   "health": "down" if state == "down" else "up",
                                   "lastScrape": stamp((900 if state == "stale" else 970)
                                                       + counter / 1000),
                                   "lastError": "connection refused" if state == "down" else ""})
                return {"activeTargets": active}
            if path.startswith("query"):
                return {"result": [{"metric": {"target_id": "s1.aiops-api"},
                                    "value": [1000, "1"]}]}
            return {"config.auto-reload": "false", "config.file": "/etc/prometheus/prometheus.yml"}

        self.api.side_effect = api

    @patch.object(d.time, "sleep")
    @patch.object(d.time, "time", return_value=1000)
    def test_first_etl_reload_rejects_down_missing_or_pre_reload_scrape_and_rolls_back(self, now, sleep):
        # Each failure restores the real no-ETL baseline, including M4 rules.
        for state in ("down", "missing", "stale"):
            with self.subTest(state=state):
                self.configure_etl(state)
                self.rules.write_text("previous M4 rules")
                self.reload.reset_mock()
                with self.assertRaisesRegex(RuntimeError, "timed out"):
                    d.deploy(self.stage, "")
                self.assertEqual(self.config.read_text(), "previous config")
                self.assertEqual(self.rules.read_text(), "previous M4 rules")
                self.assertFalse(d.etl_configured())
                self.assertFalse((self.backups / "pending").exists())
                self.assertEqual(self.reload.call_args_list,
                                 [call("existing", True), call("existing", True)])

    @patch.object(d.time, "time", return_value=1000)
    def test_first_etl_reload_accepts_successful_post_reload_scrape(self, now):
        self.configure_etl("up")
        d.deploy(self.stage, "")
        self.assertTrue(d.etl_configured())
        self.reload.assert_called_once_with("existing", True)

    @patch.object(d.time, "time", return_value=1000)
    def test_unchanged_etl_requires_up_and_recent_success(self, now):
        for state in ("down", "missing", "stale", "up"):
            with self.subTest(state=state):
                self.configure_etl(state)
                shutil.copytree(self.stage / d.PROM, self.live / d.PROM, dirs_exist_ok=True)
                if state == "up":
                    d.deploy(self.stage, "")
                else:
                    with self.assertRaisesRegex(RuntimeError, "runtime unhealthy"):
                        d.deploy(self.stage, "")
                self.reload.assert_not_called()

    @patch.object(d.time, "sleep")
    def test_bootstrap_etl_failure_is_fatal(self, sleep):
        for state in ("down", "missing", "stale"):
            with self.subTest(state=state):
                self.configure_etl(state)
                shutil.rmtree(self.live, ignore_errors=True)
                self.compose.return_value = ""
                with patch.object(d.time, "time", return_value=950), \
                        self.assertRaisesRegex(RuntimeError, "timed out"):
                    d.deploy(self.stage, "")
                self.reload.assert_not_called()

    def test_bootstrap_etl_requires_success_after_start(self):
        self.configure_etl("up")
        # First clock read establishes startup; subsequent reads observe scrapes.
        with patch.object(d.time, "time", side_effect=[950, 1000]):
            self.check_bootstrap()


class ScrapeTest(unittest.TestCase):
    @patch.object(d, "etl_configured", return_value=True)
    @patch.object(d, "api")
    def test_configured_etl_cannot_be_absent_from_both_healthy_snapshots(self, api, configured):
        etl = {"labels": {"job": "etl", "instance": "etl:9108"},
               "health": "up", "lastScrape": stamp(990), "lastError": ""}
        for active in ([], [dict(etl, health="down")], [dict(etl, lastError="failed")],
                       [dict(etl, lastScrape="")]):
            with self.subTest(active=active):
                api.return_value = {"activeTargets": active}
                self.assertFalse(d.scrapes_ok({}, False))
        api.return_value = {"activeTargets": [etl]}
        self.assertTrue(d.scrapes_ok({}, False))

    @patch.object(d.time, "time", return_value=1000)
    @patch.object(d, "etl_configured", return_value=True)
    @patch.object(d, "healthy_scrapes")
    def test_etl_timestamp_must_be_valid_recent_and_strictly_after_reload(self, healthy, configured, now):
        for value in (stamp(0), stamp(930), stamp(950), stamp(1001), "", "invalid",
                      "1970-01-01T00:16:30"):
            with self.subTest(value=value):
                healthy.return_value = {d.ETL_TARGET: value}
                self.assertFalse(d.etl_scrape_fresh(950))
        healthy.return_value = {d.ETL_TARGET: stamp(990)}
        self.assertFalse(d.etl_scrape_fresh(None))
        self.assertTrue(d.etl_scrape_fresh(950))
        healthy.return_value = {d.ETL_TARGET: stamp(930)}
        self.assertFalse(d.etl_scrape_fresh(900))  # Post-reload but too old.
        with patch.object(d, "etl_configured", return_value=False):
            healthy.return_value = {}
            self.assertTrue(d.etl_scrape_fresh(None))

    @patch.object(d, "healthy_scrapes")
    def test_etl_restore_retires_only_unconfigured_scrape(self, healthy):
        app = ("app", "10.10.1.3:8081")
        before = {app: "old", d.ETL_TARGET: "old"}
        healthy.return_value = {app: "new"}
        with patch.object(d, "etl_configured", return_value=False):
            self.assertTrue(d.scrapes_ok(before, False))
        with patch.object(d, "etl_configured", return_value=True):
            self.assertFalse(d.scrapes_ok(before, False))
            healthy.return_value[d.ETL_TARGET] = "old"
            self.assertFalse(d.scrapes_ok(before, False))
            healthy.return_value[d.ETL_TARGET] = "new"
            self.assertTrue(d.scrapes_ok(before, False))

    def test_etl_job_detection_supports_main_and_pending_pr(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(d, "LIVE", Path(tmp)):
            path = Path(tmp) / d.PROM / d.CONFIG
            self.assertFalse(d.etl_configured())
            path.parent.mkdir(parents=True)
            for name in ('etl', '"etl"', "'etl'"):
                path.write_text('scrape_configs:\n  - job_name: ' + name + '\n')
                self.assertTrue(d.etl_configured())
            path.write_text('scrape_configs:\n  - job_name: aiops-api\n')
            self.assertFalse(d.etl_configured())

    @patch.object(d, "api")
    def test_requires_up_fresh_scrapes_and_correct_source_identity(self, api):
        api_target = {"labels": {"job": "aiops-api", "instance": "aiops-api:8000"},
                      "health": "down", "lastScrape": "new"}
        node = {"labels": {"job": "node", "instance": "node0"},
                "health": "up", "lastScrape": "old"}
        sample = {"metric": {"target_id": "wrong"}, "value": [123, "1"]}
        api.side_effect = lambda path: ({"activeTargets": [api_target, node]}
                                        if path.startswith("targets") else {"result": [sample]})
        previous = {("node", "node0"): "old"}
        self.assertFalse(d.scrapes_ok({}))
        api_target["health"] = "up"
        self.assertFalse(d.scrapes_ok(previous))
        node["lastScrape"] = "new"
        self.assertFalse(d.scrapes_ok(previous))
        sample["metric"]["target_id"] = "s1.aiops-api"
        self.assertTrue(d.scrapes_ok(previous))
        sample["value"][1] = "0"
        self.assertTrue(d.scrapes_ok(previous))

    @patch.object(d, "healthy_scrapes")
    def test_baseline_retires_only_the_api_scrape(self, healthy):
        app = ("app", "10.10.1.3:8081")
        before = {app: "old", d.API_TARGET: "old"}
        for current in [{}, {app: "old"}]:
            healthy.return_value = current
            self.assertFalse(d.scrapes_ok(before, False))
        healthy.return_value = {app: "new"}
        self.assertTrue(d.scrapes_ok(before, False))


class ReloadTest(unittest.TestCase):
    @patch.object(d, "urlopen")
    def test_direct_metrics_are_required(self, urlopen):
        success = b"prometheus_config_last_reload_successful 1\n"
        stamp = b"prometheus_config_last_reload_success_timestamp_seconds 1.75e+09\n"
        urlopen.return_value = io.BytesIO(b"# HELP unrelated\n" + success + stamp)
        self.assertEqual(d.reload_metrics(), (1, 1750000000))
        urlopen.assert_called_once_with("http://127.0.0.1:9090/metrics", timeout=3)
        for payload in [success, stamp, success + stamp + stamp,
                        success + stamp.replace(b"1.75e+09", b"NaN")]:
            urlopen.return_value = io.BytesIO(payload)
            with self.assertRaises(RuntimeError):
                d.reload_metrics()

    @patch.object(d.time, "sleep")
    @patch.object(d, "run")
    @patch.object(d, "ready", return_value=True)
    @patch.object(d, "layout_ok")
    @patch.object(d, "reload_metrics")
    def test_sighup_requires_strict_advance_and_healthy_layout(self, metrics, layout, ready, run, sleep):
        for m4 in (True, False):
            metrics.side_effect = [(1, 10), (1, 10), (1, 9), (0, 11), (1, 12), (1, 12)]
            layout.side_effect = [False, True]
            self.assertEqual(d.reload_config("existing", m4), 12)
            run.assert_called_once_with("docker", "kill", "--signal=SIGHUP", "existing")
            self.assertEqual(metrics.call_count, 6)
            self.assertEqual(layout.call_args_list, [call(m4), call(m4)])
            for mock in (metrics, layout, run):
                mock.reset_mock()

    @patch.object(d.time, "sleep")
    @patch.object(d, "run")
    @patch.object(d, "layout_ok")
    @patch.object(d, "reload_metrics", return_value=(1, 100))
    def test_previous_success_never_satisfies_reload(self, metrics, layout, run, sleep):
        with self.assertRaisesRegex(RuntimeError, "timed out"):
            d.reload_config("existing", True)
        layout.assert_not_called()


class LayoutTest(unittest.TestCase):
    def setUp(self):
        self.groups = [
            {"name": group, "rules": [
                {"name": "aiops:" + name, "type": "recording", "health": "ok"}
                for name in names]} for group, names in d.RECORDINGS.items()]
        self.active = [{"labels": {"job": job, "instance": instance}}
                       for job, instance in d.BASE_TARGETS]
        self.managers = []
        responses = {"rules": {"groups": self.groups},
                     "targets?state=active": {"activeTargets": self.active},
                     "alertmanagers": {"activeAlertmanagers": self.managers}}
        mock = patch.object(d, "api", side_effect=responses.__getitem__)
        mock.start()
        self.addCleanup(mock.stop)

    def test_restore_requires_healthy_baseline_and_no_m4(self):
        self.assertTrue(d.layout_ok(False))
        self.assertFalse(d.layout_ok(True))
        self.managers.append({"url": "http://alertmanager:9093/api/v2/alerts"})
        self.assertFalse(d.layout_ok(False))
        self.managers.clear()
        self.groups[0]["rules"][0]["health"] = "err"
        self.assertFalse(d.layout_ok(False))
        self.groups[0]["rules"][0]["health"] = "ok"
        self.active.pop()
        self.assertFalse(d.layout_ok(False))

    def test_health_group_must_match_installed_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(d, "LIVE", Path(tmp)):
            health = Path(tmp) / d.PROM / d.HEALTH
            d.install(Path(d.PROM) / d.HEALTH, health)
            self.assertFalse(d.layout_ok(False))
            self.groups.append({"name": "aiops-health", "rules": [
                {"name": "aiops:" + n, "type": "recording", "health": "ok"}
                for n in d.HEALTH_RECORDINGS]})
            self.assertTrue(d.layout_ok(False))
            self.groups[-1]["rules"][0]["health"] = "err"
            self.assertFalse(d.layout_ok(False))

    def test_pending_etl_scrape_layout_is_driven_by_snapshot(self):
        with patch.object(d, "etl_configured", return_value=True):
            self.assertFalse(d.layout_ok(False))
            self.active.append({"labels": {"job": "etl", "instance": "etl:9108"}})
            self.assertTrue(d.layout_ok(False))
        with patch.object(d, "etl_configured", return_value=False):
            self.assertFalse(d.layout_ok(False))

    def test_exactly_three_healthy_alerts_in_one_group(self):
        alerts = [{"name": name, "type": "alerting", "health": "ok"}
                  for name in ("AIOpsIncidentActive", "AIOpsIncidentSourceDown", "AIOpsApiDown")]
        self.groups.append({"name": "aiops-incidents", "rules": alerts})
        self.assertFalse(d.layout_ok(False))
        self.active.append({"labels": {"job": "aiops-api", "instance": "aiops-api:8000"}})
        self.assertFalse(d.layout_ok(True))
        self.managers.append({"url": "http://alertmanager:9093/api/v2/alerts"})
        self.assertTrue(d.layout_ok(True))
        for bad in ({"health": "unknown"}, {"health": "err"}, {"lastError": "broken"},
                    {"name": "wrong"}, {"type": "recording"}):
            with patch.dict(alerts[0], bad):
                self.assertFalse(d.layout_ok(True))
        alerts.pop()
        self.assertFalse(d.layout_ok(True))
        self.groups.append({"name": "aiops-incidents", "rules": []})
        self.assertFalse(d.layout_ok(True))


class CandidateTest(unittest.TestCase):
    @patch.object(d, "compose")
    @patch.object(d, "run")
    def test_promtool_must_discover_every_rule(self, run, compose):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree(d.PROM, root / d.PROM)
            d.install(Path("alerts/rules/incidents.yml"), root / d.PROM / d.INCIDENTS)
            volume = {"type": "bind", "target": "/etc/prometheus",
                      "source": str(root / d.PROM), "read_only": True}
            service = {"image": "test", "volumes": [volume]}
            compose.return_value = json.dumps({"services": {"prometheus": service}})
            run.return_value = "Checking /etc/prometheus/rules/host.yml\nChecking /etc/prometheus/rules/lab.yml"
            with self.assertRaisesRegex(RuntimeError, "undiscovered"):
                d.validate(root)
            run.return_value += "\nChecking /etc/prometheus/rules/incidents.yml"
            with self.assertRaisesRegex(RuntimeError, "undiscovered"):
                d.validate(root)
            run.return_value += "\nChecking /etc/prometheus/rules/health.yml"
            self.assertEqual(d.validate(root), "test")
            self.assertIn("--pull=never", run.call_args.args)
            self.assertIn("--network=none", run.call_args.args)
            self.assertEqual(run.call_args.args[-3:], ("check", "config", "/etc/prometheus/prometheus.yml"))
            service["volumes"].append(dict(volume, target="/etc/prometheus/rules"))
            compose.return_value = json.dumps({"services": {"prometheus": service}})
            with self.assertRaisesRegex(RuntimeError, "directory bind"):
                d.validate(root)

    def test_honor_labels_only_on_api(self):
        config = (d.PROM / d.CONFIG).read_text()
        jobs = config.split("  - job_name: ")[1:]
        self.assertEqual([j.splitlines()[0].strip('"') for j in jobs],
                         ["prometheus", "node", "cadvisor", "blackbox", "app", "aiops-api", "etl"])
        self.assertEqual(config.count("honor_labels:"), 1)
        api_job = next(j for j in jobs if j.startswith("aiops-api\n"))
        etl_job = next(j for j in jobs if j.startswith("etl\n"))
        self.assertIn("    honor_labels: true", api_job)
        self.assertIn("          target_id: s1.aiops-api", api_job)
        self.assertIn("          service_id: aiops-api", api_job)
        self.assertNotIn("honor_labels:", etl_job)
        self.assertIn('targets: ["etl:9108"]', etl_job)
        self.assertIn("          target_id: s1.etl", etl_job)
