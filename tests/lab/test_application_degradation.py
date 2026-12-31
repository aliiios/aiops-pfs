"""Offline/local tests only: never contact lab nodes or inject a real fault."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
import threading
import sys
import unittest
from unittest.mock import patch
from http.server import ThreadingHTTPServer
from urllib.request import urlopen
from urllib.error import HTTPError

from lab.app import app, fault
from lab.scenarios import application_degradation as runner
from data.datasets.run_importer import parse_run_directory
from data.etl.catalog import load_catalog
from data.etl.normalization import build_feature_window
from ml.src.input_validation import validate_feature_window

UUID = '11111111-1111-4111-8111-111111111111'
OTHER = '22222222-2222-4222-8222-222222222222'


class Gate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.patcher = patch.object(fault, 'STATE', self.root / 'gate')
        self.patcher.start(); self.addCleanup(self.patcher.stop)
        p = patch.dict(os.environ, {'AIOPS_ALLOW_DEGRADATION': '1'})
        p.start(); self.addCleanup(p.stop)

    def test_opt_in_no_http_admin_and_duration_bounds(self):
        with patch.dict(os.environ, {'AIOPS_ALLOW_DEGRADATION': '0'}):
            self.assertFalse(fault.active())
            with self.assertRaises(ValueError): fault.control('arm', UUID, 10)
        for duration in (0, -1, 631, True):
            with self.assertRaises(ValueError): fault.control('arm', UUID, duration)
        self.assertFalse(fault.active())

    def test_expiry_does_not_depend_on_wall_clock_or_supervisor(self):
        with patch.object(fault.time, 'monotonic', return_value=100):
            self.assertTrue(fault.control('arm', UUID, 10)['active'])
        with patch.object(fault.time, 'monotonic', return_value=110), patch.object(fault.time, 'time', return_value=0):
            self.assertFalse(fault.active())
        with patch.object(fault, 'boot', return_value='different-boot'):
            self.assertFalse(fault.active())

    def test_foreign_arm_and_recovery_rejected(self):
        fault.control('arm', UUID, 10)
        with self.assertRaises(ValueError): fault.control('arm', OTHER, 10)
        with self.assertRaises(ValueError): fault.control('clear', OTHER)
        self.assertTrue(fault.active())
        fault.control('clear', UUID)
        fault.control('clear', UUID)
        self.assertFalse(fault.active())
        with self.assertRaises(ValueError): fault.control('arm', UUID, 10)
        self.assertTrue(fault.control('arm', OTHER, 10)['active'])

    def test_interrupted_arm_is_atomic_and_fail_open_for_corrupt_state(self):
        with patch.object(fault.os, 'replace', side_effect=InterruptedError):
            with self.assertRaises(InterruptedError): fault.control('arm', UUID, 10)
        self.assertFalse(fault.active())
        self.assertFalse((fault.STATE / 'gate.json').exists())
        fault.control('arm', UUID, 10)
        (fault.STATE / 'gate.json').write_text('{')
        self.assertFalse(fault.active())
        with self.assertRaises(ValueError): fault.status()

    def test_symlink_state_cannot_mutate_external_file(self):
        outside = self.root / 'external'; outside.mkdir()
        fault.STATE.symlink_to(outside)
        with self.assertRaises(ValueError): fault.control('arm', UUID, 10)
        self.assertFalse(fault.active())
        self.assertEqual(list(outside.iterdir()), [])

    def test_local_http_503_has_real_counters_metrics_survive_and_recover(self):
        app.requests = app.errors = 0
        server = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        root = 'http://127.0.0.1:' + str(server.server_port)
        def get(path):
            try:
                with urlopen(root + path, timeout=2) as response:
                    return response.status, response.read().decode()
            except HTTPError as response:
                return response.code, response.read().decode()
        self.assertEqual(get('/')[0], 200)
        self.assertEqual(get('/not-found')[0], 404)
        self.assertEqual(app.requests, 2)
        self.assertEqual(app.errors, 0)
        fault.control('arm', UUID, 10)
        self.assertEqual(get('/')[0], 503)
        self.assertEqual(get('/health')[0], 503)
        status, metrics = get('/metrics')
        self.assertEqual(status, 200)
        self.assertIn('app_requests_total 3\n', metrics)
        self.assertIn('app_errors_total 1\n', metrics)
        fault.control('clear', UUID)
        self.assertEqual(get('/health')[0], 200)
        self.assertEqual(get('/')[0], 200)
        self.assertEqual(app.errors, 1)
        self.assertEqual(app.requests, 4)


class Contract(unittest.TestCase):
    def test_real_outage_partial_but_observed_503_features_valid_without_imputation(self):
        catalog = load_catalog(); end = 1797674460
        samples = {metric: {end - s: value for s in (45, 30, 15, 0)}
                   for metric, value in {'cpu_pct': 2., 'ram_pct': 10., 'availability': 0.,
                                         'latency_ms': 1., 'err_pct': 100.}.items()}
        row = build_feature_window(catalog, 's3.lab-api', end, samples)
        self.assertEqual(row['quality'], 'valid')
        self.assertEqual(validate_feature_window(row).quality, 'valid')
        # A process outage cannot produce the app counter-derived error ratio.
        del samples['err_pct']
        row = build_feature_window(catalog, 's3.lab-api', end, samples)
        self.assertEqual(row['quality'], 'partial')
        self.assertIsNone(row['err_pct']); self.assertEqual(row['counts']['err_pct'], 0)
        self.assertEqual(validate_feature_window(row).quality, 'partial')

    def test_missing_or_ambiguous_canonical_preflight_fails_closed(self):
        rows = [{'metric': {'__name__': 'aiops:' + name, 'target_id': 's3.lab-api'},
                 'value': [runner.time.time(), '1']} for name in runner.METRICS]
        runner.canonical(rows)
        for invalid in (rows[:-1], rows[:-1] + rows[:1]):
            with self.assertRaises(ValueError): runner.canonical(invalid)
        rows[0]['value'][1] = 'NaN'
        with self.assertRaises(ValueError): runner.canonical(rows)

    def test_ansible_freshness_expressions_match_executed_promtool_regressions(self):
        import yaml
        repo = Path(__file__).resolve().parents[2]
        launch = yaml.safe_load((repo / 'infra/ansible/launch-application-degradation.yml').read_text())[0]
        task = next(t for t in launch['tasks'] if t['name'] == 'Read unique fresh canonical application features')
        tests = yaml.safe_load((repo / 'tests/prometheus/rules.test.yml').read_text())['tests']
        fresh = next(t for t in tests if t['name'] == 'Application admission freshness fresh')
        self.assertEqual(set(task['loop']), set(runner.METRICS))
        self.assertEqual([task['vars']['app_query'].replace('{{ item }}', name) for name in task['loop']],
                         [t['expr'] for t in fresh['promql_expr_test']])

    def test_phase_k6_503_observations_are_distinct_from_transport_failures(self):
        start = datetime(2026, 12, 30, tzinfo=timezone.utc)
        phases = [{'phase': phase, 'start_utc': (start + timedelta(seconds=i * 10)).isoformat(),
                   'end_utc': (start + timedelta(seconds=(i + 1) * 10)).isoformat()}
                  for i, phase in enumerate(['baseline', 'fault', 'recovery'])]
        rows = [{'iteration': i, 'start_ms': int(start.timestamp()*1000 + i*500),
                 'end_ms': int(start.timestamp()*1000 + i*500 + 1),
                 'status': 503 if 20 <= i < 40 else 200} for i in range(60)]
        log = '\n'.join('AD ' + json.dumps(r) for r in rows)
        self.assertEqual(runner.recount(log, phases)['fault']['matched'], 20)
        for r in rows[20:40]: r['status'] = 0
        with self.assertRaises(ValueError): runner.recount('\n'.join('AD ' + json.dumps(r) for r in rows), phases)


class Publication(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name); self.folder = self.root / UUID; self.folder.mkdir()
        self.state = {'run_id': UUID, 'start_utc': (datetime.now(timezone.utc) - timedelta(seconds=1800)).isoformat(),
                      'config_hash': 'a'*64, 'identity': {'id': 'original'}, 'k6_image': 'image',
                      'traffic_pause_intent': False}
        runner.atomic(self.folder/'config.json', {'scenario': 'application_degradation',
                                                'target_id': 's3.lab-api'})
        self.state['config_hash'] = runner.digest(self.folder/'config.json')
        self.pending = self.root / 'control' / 'pending.json'
        self.pending.parent.mkdir()
        runner.atomic(self.pending, self.state)
        for attr, value in [('ROOT', self.root), ('PENDING', self.pending),
                            ('CONSUMER_ROOT', Path(__file__).resolve().parents[2]),
                            ('CONSUMER_PYTHON', Path(sys.executable))]:
            p = patch.object(runner, attr, value); p.start(); self.addCleanup(p.stop)
        self.started = {'run_id': UUID, 'target_id': 's3.lab-api', 'scenario': 'application_degradation',
                        'start_utc': self.state['start_utc'], 'status': 'running', 'config_hash': self.state['config_hash'],
                        'expected_symptoms': ['http_503']}
        runner.atomic(self.folder/'run.started.ndjson', self.started)
        runner.shared.atomic_text(self.folder/'timeline.ndjson', '')
        for member in ['phases.json','phase-results.json','k6-summary.log','source-samples.ndjson',
                       'coordination.json','application_degradation.py','healthy_host.py',
                       'application-degradation.js','metric.yml','lab.yml']:
            runner.shared.atomic_text(self.folder/member, '{}\n')
        for attr, value in [('identity', self.state['identity']), ('gate', {'active': False}),
                            ('http', (200, 'Healthy')), ('command', ''), ('raw', {})]:
            p = patch.object(runner, attr, return_value=value); p.start(); self.addCleanup(p.stop)

    def snapshots(self):
        return {f.name: (f.read_bytes(), f.stat().st_mtime_ns) for f in self.folder.iterdir()}

    def test_success_importable_and_every_file_checksummed_after_cleanup(self):
        runner.recover(UUID, True)
        self.assertEqual(parse_run_directory(self.folder).status, 'done')
        self.assertFalse(self.pending.exists())
        runner.verify_bundle(self.folder)
        self.assertIn('cleanup_verified', (self.folder/'timeline.ndjson').read_text())

    def test_failure_and_interruption_are_aborted_never_completed(self):
        runner.recover(UUID, False)
        self.assertEqual(parse_run_directory(self.folder).status, 'aborted')
        before = self.snapshots(); runner.recover(UUID, True)
        self.assertEqual(self.snapshots(), before)

    def test_failed_cleanup_has_no_terminal_and_preserves_pending(self):
        with patch.object(runner, 'gate', side_effect=RuntimeError('recovery unavailable')):
            with self.assertRaises(RuntimeError): runner.recover(UUID, False)
        self.assertTrue(self.pending.exists())
        self.assertFalse((self.folder/'run.finished.ndjson').exists())
        self.assertEqual(parse_run_directory(self.folder).status, 'running')

    def test_interrupted_terminal_rename_replay_keeps_evidence_bytes(self):
        replace = runner.os.replace
        def interrupted(src, dst):
            if Path(dst).name == 'run.finished.ndjson': raise InterruptedError()
            return replace(src, dst)
        with patch.object(runner.os, 'replace', side_effect=interrupted):
            with self.assertRaises(InterruptedError): runner.recover(UUID, True)
        self.assertEqual(parse_run_directory(self.folder).status, 'running')
        self.assertTrue(self.pending.exists())
        timeline = (self.folder/'timeline.ndjson').read_bytes()
        runner.recover(UUID, False)
        self.assertEqual(parse_run_directory(self.folder).status, 'done')
        self.assertEqual((self.folder/'timeline.ndjson').read_bytes(), timeline)
        runner.verify_bundle(self.folder)

    def test_interruption_after_terminal_only_clears_pending_on_retry(self):
        unlink = Path.unlink
        def interrupted(path, *args, **kwargs):
            if path == self.pending: raise InterruptedError()
            return unlink(path, *args, **kwargs)
        with patch.object(Path, 'unlink', interrupted):
            with self.assertRaises(InterruptedError): runner.recover(UUID, True)
        before = self.snapshots()
        runner.recover(UUID, False)
        self.assertEqual(self.snapshots(), before)
        self.assertFalse(self.pending.exists())

    def test_corrupt_published_bundle_cannot_be_replayed_or_modified(self):
        runner.publish(self.folder, self.state, True)
        (self.folder/'timeline.ndjson').write_text('tampered')
        with self.assertRaises(ValueError): runner.recover(UUID)
        self.assertTrue(self.pending.exists())

    def test_actual_m2_consumer_accepts_published_bundle(self):
        from data.datasets.ground_truth_worker import validate_complete_run
        runner.recover(UUID, True)
        result = validate_complete_run(self.folder)
        self.assertEqual(result.status, 'done')
        self.assertEqual(result.config_hash, runner.digest(self.folder / 'config.json'))

    def test_staged_real_consumer_layout_without_repository_on_pythonpath(self):
        import shutil
        repo = Path(__file__).resolve().parents[2]
        staged = self.root / 'isolated-consumer'
        for relative in runner.CONSUMER_FILES:
            source = repo / ('data/etl/requirements.txt' if relative == 'requirements.txt' else relative)
            destination = staged / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
        with patch.object(runner, 'CONSUMER_ROOT', staged):
            runner.recover(UUID, True)
            runner.verify_bundle(self.folder)

    def test_config_hash_mismatches_never_expose_terminal(self):
        for member in ('config.json', 'run.started.ndjson', 'pending.json'):
            with self.subTest(member=member):
                path = self.pending if member == 'pending.json' else self.folder / member
                original = path.read_bytes()
                value = json.loads(original)
                value['config_hash' if member != 'config.json' else 'tampered'] = 'b'*64
                runner.atomic(path, value)
                with self.assertRaises(ValueError): runner.recover(UUID, True)
                self.assertFalse((self.folder / 'run.finished.ndjson').exists())
                self.assertTrue(self.pending.exists())
                path.write_bytes(original)
                staged = self.folder / '.terminal'
                if staged.exists(): staged.unlink()

    def test_invalid_terminal_rejected_by_real_m2_consumer_before_rename(self):
        runner.publish(self.folder, self.state, True)
        terminal = self.folder / 'run.finished.ndjson'
        value = json.loads(terminal.read_text())
        terminal.unlink(); value['end_utc'] = 'invalid'
        runner.atomic(self.folder / '.terminal', value)
        with self.assertRaises(runner.subprocess.CalledProcessError): runner.publish(self.folder, self.state, True)
        self.assertFalse(terminal.exists())

    def test_real_consumer_unavailable_never_publishes_and_retry_succeeds(self):
        with patch.object(runner, 'CONSUMER_PYTHON', self.root / 'missing-python'):
            with self.assertRaises(FileNotFoundError): runner.recover(UUID, True)
        from data.datasets.ground_truth_worker import validate_complete_run
        self.assertIsNone(validate_complete_run(self.folder))
        timeline = (self.folder / 'timeline.ndjson').read_bytes()
        runner.recover(UUID, False)
        self.assertEqual(validate_complete_run(self.folder).status, 'done')
        self.assertEqual((self.folder / 'timeline.ndjson').read_bytes(), timeline)

    def prepare_interrupted(self):
        (self.folder / 'run.started.ndjson').unlink()
        self.state['preparation_only'] = True
        runner.atomic(self.pending, self.state)
        return self.snapshots()

    def test_interrupted_preparation_recovers_without_inventing_run_records(self):
        from data.datasets.ground_truth_worker import validate_complete_run
        before = self.prepare_interrupted()
        runner.recover(UUID)
        self.assertEqual(self.snapshots(), before)
        self.assertIsNone(validate_complete_run(self.folder))
        self.assertFalse(self.pending.exists())
        receipt = self.pending.parent / ('preparation-recovery-' + UUID + '.json')
        self.assertEqual(json.loads(receipt.read_text())['state'], 'preparation_recovered_not_started')
        runner.recover(UUID)
        self.assertEqual(self.snapshots(), before)

    def test_interrupted_preparation_receipt_replays_after_pending_unlink_failure(self):
        before = self.prepare_interrupted()
        unlink = Path.unlink
        def interrupted(path, *args, **kwargs):
            if path == self.pending: raise InterruptedError()
            return unlink(path, *args, **kwargs)
        with patch.object(Path, 'unlink', interrupted):
            with self.assertRaises(InterruptedError): runner.recover(UUID)
        receipt = self.pending.parent / ('preparation-recovery-' + UUID + '.json')
        receipt_before = (receipt.read_bytes(), receipt.stat().st_mtime_ns)
        runner.recover(UUID)
        self.assertEqual((receipt.read_bytes(), receipt.stat().st_mtime_ns), receipt_before)
        self.assertEqual(self.snapshots(), before)
        self.assertFalse(self.pending.exists())

    def test_interrupted_preparation_receipt_publication_retains_pending_and_replays(self):
        before = self.prepare_interrupted()
        atomic = runner.atomic
        def interrupted(path, value):
            if path.name.startswith('preparation-recovery-'): raise InterruptedError()
            return atomic(path, value)
        with patch.object(runner, 'atomic', interrupted):
            with self.assertRaises(InterruptedError): runner.recover(UUID)
        self.assertTrue(self.pending.exists())
        self.assertEqual(self.snapshots(), before)
        runner.recover(UUID)
        self.assertFalse(self.pending.exists())
        self.assertEqual(self.snapshots(), before)

    def test_missing_start_without_preparation_intent_stays_fail_closed(self):
        (self.folder / 'run.started.ndjson').unlink()
        before = self.snapshots()
        with self.assertRaises(ValueError): runner.recover(UUID)
        self.assertEqual(self.snapshots(), before)
        self.assertTrue(self.pending.exists())

    def test_run_interrupted_after_pending_before_start_recovers_exact_preparation(self):
        from types import SimpleNamespace
        from data.datasets.ground_truth_worker import validate_complete_run
        args = SimpleNamespace(run_id=OTHER, baseline_s=600, fault_s=600, recovery_s=600,
                               coordination_ref='offline regression', assets={}, global_preflight=[])
        details = {'identity': self.state['identity'], 'k6_image': 'image'}
        atomic = runner.atomic
        snapshot = {}
        def interrupted(path, value):
            if path.name == 'run.started.ndjson':
                self.assertTrue(self.pending.exists())
                snapshot.update({p.name: (p.read_bytes(), p.stat().st_mtime_ns)
                                 for p in path.parent.iterdir()})
                raise InterruptedError('crash before start publication')
            return atomic(path, value)
        with patch.object(runner, 'plan', return_value=details), patch.object(runner, 'atomic', interrupted):
            with self.assertRaises(InterruptedError): runner.run(args)
        folder = self.root / OTHER
        self.assertEqual({p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in folder.iterdir()}, snapshot)
        self.assertIsNone(validate_complete_run(folder))
        self.assertFalse(self.pending.exists())

    def test_archived_configuration_source_hash_mismatch_blocks_completion(self):
        config = json.loads((self.folder / 'config.json').read_text())
        config['assets_sha256'] = {'/staged/lab.yml': 'b'*64}
        runner.atomic(self.folder / 'config.json', config)
        self.state['config_hash'] = runner.digest(self.folder / 'config.json')
        self.started['config_hash'] = self.state['config_hash']
        runner.atomic(self.folder / 'run.started.ndjson', self.started)
        runner.atomic(self.pending, self.state)
        with self.assertRaisesRegex(ValueError, 'archived source hash mismatch'):
            runner.recover(UUID, True)
        self.assertFalse((self.folder / 'run.finished.ndjson').exists())

    def test_failed_preparation_recovery_never_discards_pending(self):
        before = self.prepare_interrupted()
        with patch.object(runner, 'http', return_value=(503, 'bad')):
            with self.assertRaises(ValueError): runner.recover(UUID)
        self.assertEqual(self.snapshots(), before)
        self.assertTrue(self.pending.exists())

    def test_foreign_run_never_recovers_original(self):
        with self.assertRaises(ValueError): runner.recover(OTHER)
        runner.gate.assert_not_called()


    def test_missing_phase_evidence_never_publishes_completed(self):
        (self.folder / 'phase-results.json').unlink()
        with self.assertRaises(ValueError): runner.recover(UUID, True)
        self.assertFalse((self.folder / 'run.finished.ndjson').exists())
        self.assertTrue(self.pending.exists())

    def test_failed_directory_fsync_never_exposes_completion(self):
        real = runner.os.fsync
        import stat
        def fsync(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode): raise OSError('interrupted durability')
            return real(fd)
        with patch.object(runner.os, 'fsync', side_effect=fsync):
            with self.assertRaises(OSError): runner.recover(UUID, True)
        self.assertFalse((self.folder / 'run.finished.ndjson').exists())
        self.assertTrue(self.pending.exists())


class Admission(unittest.TestCase):
    def args(self):
        from types import SimpleNamespace
        return SimpleNamespace(run_id=UUID, baseline_s=600, fault_s=600, recovery_s=600,
                               coordination_ref='M2/M3 review window',
                               global_preflight=[{'host':h,'utc':runner.utc(),'horizon_s':2160,'findings':[]}
                                                 for h in ['node0','node1','node2']],
                               assets={},canonical_preflight=[],app_control_sha='')

    def test_node0_and_unbounded_duration_rejected_without_touching_app(self):
        for host, seconds in [('node0',600),('node2',601)]:
            args=self.args();args.fault_s=seconds
            with patch.object(runner.socket,'gethostname',return_value=host), \
                 patch.object(runner.os,'geteuid',return_value=0), \
                 patch.object(runner.os.path,'ismount',return_value=True), \
                 patch.object(runner,'gate') as gate:
                with self.assertRaises(ValueError):runner.plan(args)
                gate.assert_not_called()

    def test_active_or_uncertain_maintenance_blocks_before_app_access(self):
        args=self.args();args.global_preflight[0]['findings']=[{'surface':'uncertain_timer'}]
        with patch.object(runner.socket,'gethostname',return_value='node2'), \
             patch.object(runner.os,'geteuid',return_value=0), \
             patch.object(runner.os.path,'ismount',return_value=True), \
             patch.object(runner,'gate') as gate:
            with self.assertRaises(ValueError):runner.plan(args)
            gate.assert_not_called()

    def test_legacy_pending_and_existing_uuid_never_overwritten(self):
        args=self.args()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/UUID).mkdir();(root/UUID/'historical').write_text('preserve')
            with patch.object(runner,'ROOT',root),patch.object(runner,'PENDING',root/'pending.json'), \
                 patch.object(runner.socket,'gethostname',return_value='node2'), \
                 patch.object(runner.os,'geteuid',return_value=0), \
                 patch.object(runner.os.path,'ismount',return_value=True), \
                 patch.object(runner,'gate') as gate:
                with self.assertRaises(ValueError):runner.plan(args)
                self.assertEqual((root/UUID/'historical').read_text(),'preserve')
                gate.assert_not_called()
