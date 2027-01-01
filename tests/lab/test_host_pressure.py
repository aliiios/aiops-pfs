"""Offline host scenarios: no live load, service, memory allocation or SSH."""
from datetime import datetime, timedelta, timezone
from contextlib import nullcontext
import fcntl
import json
import os
from pathlib import Path
import tempfile
import subprocess
import sys
import threading
import queue
import shutil
import socket
import types
import unittest
from unittest.mock import MagicMock, patch

from data.datasets.run_importer import parse_run_directory
from lab.scenarios import host_pressure as h

UUID = '11111111-1111-4111-8111-111111111111'


class Budgets(unittest.TestCase):
    def setUp(self):
        self.mem = {'MemTotal': 64 * 1024 * h.MIB, 'MemAvailable': 48 * 1024 * h.MIB, 'SwapFree': 0}

    def test_native_cpu_signal_with_reserved_cores_and_memory(self):
        p = h.budget('cpu', list(range(32)), self.mem)
        self.assertEqual(p['workers'], 16)
        self.assertEqual(p['cpus'], list(range(16)))
        self.assertEqual(p['cpu_quota_pct'], 1600)
        self.assertEqual(p['reserved_cpu_count'], 8)
        self.assertEqual(p['payload_memory_max'], 512 * h.MIB)
        self.assertEqual(h.budget('cpu', list(range(4)), self.mem)['workers'], 2)

    def test_ram_is_additional_resident_bytes_not_container_percent(self):
        p = h.budget('ram', list(range(32)), self.mem)
        self.assertEqual(p['allocation_bytes'], 8192 * h.MIB)
        self.assertEqual(p['planned_ram_delta_pct'], 12.5)
        self.assertEqual(p['cpu_quota_pct'], 25)
        self.assertGreaterEqual(p['memory_reserve_bytes'], self.mem['MemTotal'] / 4)

    def test_rejects_unsafe_or_negligible_parameters(self):
        for kwargs in [{'cpu_percent': 76}, {'cpu_percent': 0}, {'ram_mib': 32769},
                       {'ram_mib': 256}, {'ram_mib': 32768}]:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                h.budget('ram', list(range(32)), self.mem, **kwargs)
        with self.assertRaises(ValueError):
            h.budget('cpu', [0, 1], self.mem)
        with self.assertRaises(ValueError):
            h.budget('ram', list(range(32)), dict(self.mem, MemAvailable=17000 * h.MIB))
        with self.assertRaises(ValueError):
            h.budget('cpu', list(range(256)), self.mem, 75)

    def test_fresh_canonical_identity_and_nan_absence(self):
        def row(name):
            return {'metric': {'__name__': 'aiops:' + name, 'target_id': 's3.host'},
                    'value': [h.time.time(), '1.5']}
        data = {name: row(name) for name in ('cpu_pct', 'ram_pct')}
        self.assertEqual(h.canonical_preflight(data), {'cpu_pct': 1.5, 'ram_pct': 1.5})
        for value in ['NaN', 'Inf', '-1', '101']:
            bad = json.loads(json.dumps(data));bad['cpu_pct']['value'][1] = value
            with self.assertRaises(ValueError):h.canonical_preflight(bad)
        data['cpu_pct']['metric']['target_id'] = 's3.lab-api'
        with self.assertRaises(ValueError):h.canonical_preflight(data)

    def test_probe_freshness_and_maintenance_conflicts(self):
        probes = [{'host': n, 'utc': h.utc(), 'findings': []} for n in ['node0', 'node1', 'node2']]
        h.check_probes(probes)
        probes[0]['findings'] = [{'surface': 'maintenance'}]
        with self.assertRaises(ValueError):h.check_probes(probes)
        probes[0]['findings'] = []
        probes[0]['utc'] = (datetime.now(timezone.utc) - timedelta(seconds=121)).isoformat()
        with self.assertRaises(ValueError):h.check_probes(probes)

    def test_native_node_identity_is_mandatory_before_any_load(self):
        args = types.SimpleNamespace(run_id=UUID)
        with patch.object(h, 'command', return_value='node0'), self.assertRaises(ValueError):
            h.plan(args)
        with patch.object(h.os.path, 'ismount', return_value=False), patch.object(h, 'command', return_value='node2'), self.assertRaises(ValueError):
            h.plan(args)


class Evidence(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name);self.run = self.root / UUID;self.run.mkdir()
        self.pending = self.root / 'pending.json'
        for key, value in [('ROOT', self.root), ('PENDING', self.pending)]:
            p = patch.object(h, key, value);p.start();self.addCleanup(p.stop)
        self.started = {'run_id': UUID, 'target_id': 's3.host', 'scenario': 'cpu_pressure',
                        'start_utc': (datetime.now(timezone.utc) - timedelta(seconds=1800)).isoformat(),
                        'status': 'running', 'config_hash': 'a' * 64}
        (self.run / 'run.started.ndjson').write_text(json.dumps(self.started))
        (self.run / 'timeline.ndjson').write_text('')
        (self.run / 'source-samples.ndjson').write_text('original\n')
        h.atomic(self.pending, {'run_id': UUID, 'verified_phases': True})
        for function in ['stop_payload', 'service_identity']:
            p = patch.object(h, function);p.start();self.addCleanup(p.stop)

    def test_success_failure_and_interruption_parse_in_m2_without_labels(self):
        for code, status in [(0, 'done'), (1, 'aborted'), (143, 'aborted')]:
            with self.subTest(code=code):
                (self.run / 'run.finished.ndjson').unlink(missing_ok=True)
                h.atomic(self.pending, {'run_id': UUID, 'verified_phases': True})
                h.cleanup_locked(UUID, code)
                record = parse_run_directory(self.run)
                self.assertEqual((record.target_id, record.scenario, record.status), ('s3.host', 'cpu_pressure', status))
                evidence = json.loads((self.run / 'evidence.json').read_text())
                self.assertFalse(evidence['labels_assigned']);self.assertFalse(evidence['partitions_assigned'])

    def test_no_terminal_publication_before_cleanup_and_health(self):
        for function in ['stop_payload', 'service_identity']:
            with self.subTest(function=function), patch.object(h, function, side_effect=RuntimeError('not safe')):
                with self.assertRaises(RuntimeError):h.cleanup_locked(UUID, 0)
                self.assertFalse((self.run / 'run.finished.ndjson').exists())
                self.assertTrue(self.pending.exists())

    def test_unverified_success_fails_closed(self):
        h.atomic(self.pending, {'run_id': UUID})
        with self.assertRaises(ValueError):h.cleanup_locked(UUID, 0)
        self.assertFalse((self.run / 'run.finished.ndjson').exists())

    def test_publication_interruption_replays_exact_outcome(self):
        actual = h.atomic
        def interrupt(path, data):
            if path.name == 'run.finished.ndjson':raise InterruptedError('before publication')
            return actual(path, data)
        with patch.object(h, 'atomic', side_effect=interrupt), self.assertRaises(InterruptedError):
            h.cleanup_locked(UUID, 0)
        state = json.loads(self.pending.read_text())
        self.assertEqual(state['completion']['exit_code'], 0)
        h.cleanup_locked(UUID)
        self.assertEqual(parse_run_directory(self.run).status, 'done')

    def test_after_publication_retry_freezes_all_transferable_bytes_and_mtimes(self):
        actual = Path.unlink
        def interrupt(path, *args, **kwargs):
            if path == self.pending:raise InterruptedError('terminal already visible')
            return actual(path, *args, **kwargs)
        with patch.object(Path, 'unlink', interrupt), self.assertRaises(InterruptedError):
            h.cleanup_locked(UUID, 0)
        before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns, p.stat().st_ino) for p in self.run.iterdir()}
        with patch.object(h, 'append', side_effect=AssertionError('must remain frozen')), patch.object(h, 'stop_payload') as stop:
            h.cleanup_locked(UUID);h.cleanup_locked(UUID)
            stop.assert_not_called()
        self.assertEqual(before, {p.name: (p.read_bytes(), p.stat().st_mtime_ns, p.stat().st_ino) for p in self.run.iterdir()})

    def test_cleanup_uses_one_lock_and_rejects_other_run_and_symlink(self):
        h.atomic(self.pending, {'run_id': 'other'})
        with self.assertRaises(ValueError):h.cleanup_locked(UUID)
        lock = self.root / 'scenario.lock'
        with patch.object(h, 'LOCK', lock), h.scenario_lock(), lock.open('a') as second:
            with self.assertRaises(BlockingIOError):fcntl.flock(second, fcntl.LOCK_EX | fcntl.LOCK_NB)
        h.atomic(self.pending, {'run_id': UUID})
        (self.run / 'link').symlink_to(self.run / 'source-samples.ndjson')
        with self.assertRaises(ValueError):h.cleanup_locked(UUID)

    def test_incomplete_phase_is_not_successful_ground_truth(self):
        with self.assertRaises(InterruptedError):
            h.phase(self.run, 'fault', lambda: (_ for _ in ()).throw(InterruptedError()))
        record = json.loads((self.run / 'phases.ndjson').read_text())
        self.assertFalse(record['complete']);self.assertTrue(record['start_utc'].endswith('Z'))


class Safeguards(unittest.TestCase):
    @unittest.skipUnless(shutil.which('systemctl'), 'systemctl transport fixture required')
    def test_disconnected_inspection_causes_no_lock_peer_for_both_modes(self):
        # Reproduce the two observed errors without querying a real system bus.
        for mode in ('cpu', 'ram'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp);bus=root/'bus.sock'
                with socket.socket(socket.AF_UNIX) as server:
                    server.bind(str(bus));server.listen(1);server.settimeout(3)
                    def disconnect():
                        with server.accept()[0]:pass
                    thread=threading.Thread(target=disconnect);thread.start()
                    with patch.dict(os.environ,{'DBUS_SYSTEM_BUS_ADDRESS':'unix:path='+str(bus)}):
                        with self.assertRaises(subprocess.CalledProcessError):
                            h.properties(h.names(UUID)[1])
                    thread.join(timeout=3);self.assertFalse(thread.is_alive())
                with patch.object(h,'LOCK',root/'scenario.lock'),h.lease_server(UUID) as listener:
                    listener.settimeout(.02)
                    with self.assertRaises(TimeoutError):h.transfer_lease(listener,42,os.getpid())

    def test_payload_cgroup_identity_fails_closed_without_bus_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);proc=root/'proc';(proc/'self').mkdir(parents=True)
            hierarchy=root/'cgroup';hierarchy.mkdir();unit=h.names(UUID)[1]
            for text in ('1:cpu:/system.slice/'+unit, '0::/',
                         '0::/system.slice/foreign.service', '0::/../'+unit,
                         '0::/system.slice/'+unit+'\n1:memory:/other',
                         '0::/missing/'+unit):
                (proc/'self/cgroup').write_text(text+'\n')
                with self.subTest(text=text),patch.object(h,'PROC',proc),patch.object(h,'CGROUP',hierarchy), \
                     patch.object(h,'properties',side_effect=AssertionError('no host bus fallback')), \
                     self.assertRaises(ValueError):h.payload_properties(UUID)
            outside=root/'outside';outside.mkdir();(hierarchy/unit).symlink_to(outside)
            (proc/'self/cgroup').write_text('0::/'+unit+'\n')
            with patch.object(h,'PROC',proc),patch.object(h,'CGROUP',hierarchy),self.assertRaises(ValueError):
                h.payload_properties(UUID)

    def test_cpu_and_ram_reach_readiness_without_bus_and_release_resources(self):
        for mode in ('cpu','ram'):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp);unit=h.names(UUID)[1];proc=root/'proc';(proc/'self').mkdir(parents=True)
                (proc/'self/cgroup').write_text('0::/system.slice/'+unit+'\n')
                hierarchy=root/'cgroup';group=hierarchy/'system.slice'/unit;group.mkdir(parents=True)
                allocation=4096 if mode=='ram' else 0;workers=0 if mode=='ram' else 2
                # Small fake units; mappings/children are mocks, never host load.
                for key,value in {'cpu.max':'25000 100000' if mode=='ram' else '200000 100000',
                                  'memory.max':str(allocation+128*16 if mode=='ram' else 512*16),
                                  'memory.swap.max':'0','cpuset.cpus.effective':'0-1'}.items():
                    (group/key).write_text(value)
                directory=root/('aiops-host-load-'+UUID);directory.mkdir()
                args=types.SimpleNamespace(run_id=UUID,mode=mode,pressure_s=600,workers=workers,allocation_bytes=allocation)
                blocks=[];children=[];ctx=MagicMock();fds=[]
                def child(*_,**__):
                    value=MagicMock();children.append(value);return value
                ctx.Process.side_effect=child
                def allocate(*_,**__):
                    value=MagicMock();blocks.append(value);return value
                def lease(_):
                    fd=os.open(os.devnull,os.O_RDONLY);fds.append(fd);return fd
                with patch.object(h,'PROC',proc),patch.object(h,'CGROUP',hierarchy), \
                     patch.object(h,'RUNTIME',root),patch.object(h,'MIB',16), \
                     patch.dict(os.environ,{'RUNTIME_DIRECTORY':str(directory)}), \
                     patch.object(h.os,'geteuid',return_value=1234),patch.object(h.os,'cpu_count',return_value=32), \
                     patch.object(h.os,'sched_getaffinity',return_value={0,1}), \
                     patch.object(h,'command',side_effect=lambda *argv:'node2' if argv==('hostname','-s') else (_ for _ in ()).throw(AssertionError('host bus unavailable'))), \
                     patch.object(h,'properties',side_effect=AssertionError('host bus unavailable')), \
                     patch.object(h,'memory',return_value={'MemTotal':1024*1024,'MemAvailable':900000,'SwapFree':0}), \
                     patch.object(h,'receive_lease',side_effect=lease) as received, \
                     patch.object(h.multiprocessing,'get_context',return_value=ctx),patch.object(h.mmap,'mmap',side_effect=allocate), \
                     patch.object(h,'atomic',side_effect=InterruptedError('after ready')) as ready:
                    with self.assertRaisesRegex(InterruptedError,'after ready'):h.payload(args)
                    self.assertEqual(ready.call_args.args[1]['mode'],mode);received.assert_called_once_with(UUID)
                    # Effective cgroup checks still run before any lease/load.
                    (group/'memory.swap.max').write_text('1')
                    received.reset_mock()
                    with self.assertRaisesRegex(ValueError,'actual cgroup limits'):h.payload(args)
                    received.assert_not_called()
                self.assertEqual(len(children),workers)
                for process in children:
                    process.start.assert_called_once();process.terminate.assert_called_once();process.join.assert_called_once_with(timeout=2)
                self.assertEqual(len(blocks),16 if mode=='ram' else 0)
                for block in blocks:block.close.assert_called_once()
                for fd in fds:
                    with self.assertRaises(OSError):os.fstat(fd)

    def test_isolated_staged_help_imports_sidecar_without_admission(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'host_pressure.py').write_bytes(Path(h.__file__).read_bytes())
            (root/'healthy_host.py').write_bytes(Path(h.shared.__file__).read_bytes())
            result=subprocess.run([sys.executable,'-IB',str(root/'host_pressure.py'),'--help'],capture_output=True,text=True,timeout=10)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertIn('recover',result.stdout)
            self.assertEqual({p.name for p in root.iterdir()},{'host_pressure.py','healthy_host.py'})

    def test_actual_cgroup_limits_and_affinity_must_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp);group = root / 'payload';group.mkdir()
            for name, value in {'cpu.max':'1600000 100000', 'memory.max':str(512*h.MIB),
                                'memory.swap.max':'0', 'cpuset.cpus.effective':'0-15'}.items():
                (group/name).write_text(value)
            with patch.object(h, 'CGROUP', root):
                h.verify_limits({'ControlGroup':'/payload'}, 512*h.MIB, 1600, list(range(16)))
                with self.assertRaises(ValueError):h.verify_limits({'ControlGroup':'/payload'}, 512*h.MIB, 1500)
                with self.assertRaises(ValueError):h.verify_limits({'ControlGroup':'/payload'}, 512*h.MIB, 1700)
                with self.assertRaises(ValueError):h.verify_limits({'ControlGroup':'/payload'}, 512*h.MIB, 1600, [0,1])
                (group/'memory.swap.max').write_text('1')
                with self.assertRaises(ValueError):h.verify_limits({'ControlGroup':'/payload'}, 512*h.MIB, 1600)

    def test_only_owned_load_is_stopped_never_application_or_exporters(self):
        unit = h.names(UUID)[1]
        with patch.object(h, 'properties', side_effect=[{'LoadState':'loaded','Id':unit}, {'ActiveState':'inactive'}]), patch.object(h, 'command') as cmd:
            h.stop_payload(UUID)
            cmd.assert_called_once_with('systemctl','stop',unit)
        with self.assertRaises(ValueError):h.stop_payload('docker.service')

    def test_ram_payload_guard_precedes_all_allocation(self):
        args = types.SimpleNamespace(run_id=UUID, pressure_s=600, mode='ram', workers=0, allocation_bytes=8192*h.MIB)
        with patch.object(h.os, 'geteuid', return_value=0), patch.object(h.mmap, 'mmap') as allocation:
            with self.assertRaises(ValueError):h.payload(args)
            allocation.assert_not_called()

    def test_service_change_prevents_more_samples(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)/UUID;run.mkdir()
            identity = {'boot_id':'original','device':1}
            config = {'admission':{'identity':identity,'cpus':[0,1,2,3]},'profile_source_sha256':'known',
                      'worker_sha256':'known','helper_sha256':'known','services':{'app':'original'}}
            with patch.object(h.shared,'host_identity',return_value=identity), patch.object(h,'digest',return_value='known'), patch.object(h.os,'sched_getaffinity',return_value={0,1,2,3}), patch.object(h,'findings',return_value=[]), patch.object(h,'service_identity',return_value={'app':'restarted'}), patch.object(h.shared,'raw_sample') as sample:
                with self.assertRaises(ValueError):h.guard(run,config)
                sample.assert_not_called()

    def test_memory_reserve_and_swap_loss_abort_before_more_source_samples(self):
        with tempfile.TemporaryDirectory() as tmp:
            run=Path(tmp)/UUID;run.mkdir();identity={'boot_id':'known','device':1}
            config={'admission':{'identity':identity,'cpus':[0,1,2,3],
                    'limits':{'memory_reserve_bytes':4096*h.MIB},'initial_memory':{'SwapFree':256*h.MIB}},
                    'profile_source_sha256':'known','worker_sha256':'known','helper_sha256':'known','services':{}}
            for mem in [{'MemAvailable':4000*h.MIB,'SwapFree':256*h.MIB},
                        {'MemAvailable':5000*h.MIB,'SwapFree':0}]:
                with patch.object(h.shared,'host_identity',return_value=identity),patch.object(h,'digest',return_value='known'),patch.object(h.os,'sched_getaffinity',return_value={0,1,2,3}),patch.object(h,'findings',return_value=[]),patch.object(h,'service_identity',return_value={}),patch.object(h,'memory',return_value=mem),patch.object(h.shared,'raw_sample') as sample:
                    with self.assertRaises(ValueError):h.guard(run,config)
                    sample.assert_not_called()

    def test_memory_psi_thresholds_and_missing_counters_fail_closed(self):
        for text in ['some avg10=5.01\nfull avg10=0\n','some avg10=0\nfull avg10=0.51\n','some avg10=0\n','some avg10=nan\nfull avg10=0\n']:
            with patch.object(Path,'read_text',return_value=text),self.assertRaises(ValueError):h.pressure_memory()

    def test_clock_reversal_never_creates_successful_phase(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)
            with patch.object(h,'utc',side_effect=['2026-12-29T00:01:00Z','2026-12-29T00:00:00Z']),self.assertRaises(ValueError):
                h.phase(path,'fault',lambda:None)
            self.assertFalse(json.loads((path/'phases.ndjson').read_text())['complete'])

    def test_conflict_filter_exempts_only_own_units_not_other_runs(self):
        own = h.names(UUID)[0]
        rows = [{'surface':'systemd','unit':own}, {'surface':'systemd','unit':'aiops-host-experiment-OTHER.service'},
                {'surface':'unfinished_fault','run_id':UUID}, {'surface':'unresolved_run','run_id':'legacy'}]
        with patch.object(h.shared,'conflicts',return_value=rows), patch.object(h,'PENDING',Path('/does-not-exist')):
            self.assertEqual(h.findings(UUID),[rows[1],rows[3]])

    def test_payload_submission_is_unprivileged_bounded_and_bound_to_supervisor(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);run=root/UUID;run.mkdir();ready=root/('aiops-host-load-'+UUID);ready.mkdir()
            h.atomic(ready/'ready.json',{'run_id':UUID,'pid':123,'mode':'cpu','allocation_bytes':0})
            config={'mode':'cpu','pressure_s':600,'admission':{'limits':{'cpu_quota_pct':1600,
                    'payload_memory_max':512*h.MIB,'workers':16,'allocation_bytes':0,'cpus':list(range(16))}}}
            with patch.object(h,'RUNTIME',root),patch.object(h,'guard'),patch.object(h,'properties',return_value={'MainPID':'123'}),patch.object(h,'lease_server',return_value=nullcontext(MagicMock())),patch.object(h,'transfer_lease') as transfer,patch.object(h,'command') as cmd:
                h.start_payload(run,config,42)
                self.assertEqual(transfer.call_args.args[1:],(42,123))
                argv=cmd.call_args.args
                for expected in ['--no-block','--property=DynamicUser=yes','--property=PrivateNetwork=yes',
                                 '--property=MemorySwapMax=0','--property=RuntimeMaxSec=750',
                                 '--property=BindsTo='+h.names(UUID)[0],'--property=CPUQuota=1600%']:
                    self.assertIn(expected,argv)
                self.assertTrue((run/'payload-ready.json').exists())

    def test_mocked_ram_pages_touched_and_freed_on_interruption(self):
        args=types.SimpleNamespace(run_id=UUID,pressure_s=600,mode='ram',workers=0,allocation_bytes=4096)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);directory=root/('aiops-host-load-'+UUID);directory.mkdir()
            blocks=[]
            def allocate(*_,**__):
                b=MagicMock();blocks.append(b);return b
            with patch.object(h,'MIB',16),patch.object(h,'RUNTIME',root),patch.dict(h.os.environ,{'RUNTIME_DIRECTORY':str(directory)}),patch.object(h.os,'geteuid',return_value=1234),patch.object(h.os,'cpu_count',return_value=32),patch.object(h,'command',return_value='node2'),patch.object(h,'payload_properties',return_value={'Id':h.names(UUID)[1],'MainPID':str(os.getpid())}),patch.object(h,'memory',return_value={'MemTotal':1024*1024,'MemAvailable':900000,'SwapFree':0}),patch.object(h,'verify_limits'),patch.object(h,'receive_lease',side_effect=lambda _:os.open(os.devnull,os.O_RDONLY)),patch.object(h.mmap,'mmap',side_effect=allocate),patch.object(h,'atomic',side_effect=InterruptedError('interrupt before ready')):
                with self.assertRaises(InterruptedError):h.payload(args)
                self.assertEqual(len(blocks),16)
                for block in blocks:
                    block.__setitem__.assert_called_once_with(0,1)
                    block.close.assert_called_once()

    def test_cpu_children_terminate_after_interruption_without_real_forks(self):
        args=types.SimpleNamespace(run_id=UUID,pressure_s=600,mode='cpu',workers=2,allocation_bytes=0)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);directory=root/('aiops-host-load-'+UUID);directory.mkdir()
            ctx=MagicMock();children=[MagicMock(),MagicMock()];ctx.Process.side_effect=children
            with patch.object(h,'RUNTIME',root),patch.dict(h.os.environ,{'RUNTIME_DIRECTORY':str(directory)}),patch.object(h.os,'geteuid',return_value=1234),patch.object(h.os,'cpu_count',return_value=32),patch.object(h.os,'sched_getaffinity',return_value={0,1}),patch.object(h,'command',return_value='node2'),patch.object(h,'payload_properties',return_value={'Id':h.names(UUID)[1],'MainPID':str(os.getpid())}),patch.object(h,'memory',return_value={'MemTotal':64*1024*h.MIB,'MemAvailable':48*1024*h.MIB,'SwapFree':0}),patch.object(h,'verify_limits'),patch.object(h,'receive_lease',side_effect=lambda _:os.open(os.devnull,os.O_RDONLY)),patch.object(h.multiprocessing,'get_context',return_value=ctx),patch.object(h,'atomic',side_effect=InterruptedError()):
                with self.assertRaises(InterruptedError):h.payload(args)
            self.assertEqual(ctx.Process.call_count,2)
            for child in children:
                child.start.assert_called_once();child.terminate.assert_called_once();child.join.assert_called_once_with(timeout=2)

    def test_same_flock_survives_supervisor_descriptor_close_until_payload_exits(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock=Path(tmp)/'scenario.lock';received=queue.Queue()
            with patch.object(h,'LOCK',lock):
                supervisor=lock.open('a');self.addCleanup(supervisor.close)
                fcntl.flock(supervisor,fcntl.LOCK_EX|fcntl.LOCK_NB)
                def client():
                    try:received.put(h.receive_lease(UUID))
                    except BaseException as error:received.put(error)
                with h.lease_server(UUID) as listener:
                    thread=threading.Thread(target=client);thread.start()
                    h.transfer_lease(listener,supervisor.fileno(),os.getpid())
                    thread.join(timeout=5);self.assertFalse(thread.is_alive())
                descriptor=received.get(timeout=1)
                if isinstance(descriptor,BaseException):raise descriptor
                try:
                    supervisor.close()  # Simulated supervisor loss: duplicate still fences load.
                    with lock.open('a') as contender:
                        with self.assertRaises(BlockingIOError):fcntl.flock(contender,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    os.close(descriptor);descriptor=None
                    with lock.open('a') as contender:fcntl.flock(contender,fcntl.LOCK_EX|fcntl.LOCK_NB)
                finally:
                    supervisor.close()
                    if descriptor is not None:os.close(descriptor)

    def test_payload_cannot_start_without_the_supervisor_lock(self):
        with self.assertRaises(ValueError):h.start_payload(Path('/tmp')/UUID,{})

    def test_lock_descriptor_is_never_sent_to_another_process(self):
        peer=MagicMock();peer.getsockopt.return_value=h.struct.pack('3i',999,123,123)
        connection=MagicMock();connection.__enter__.return_value=peer
        listener=MagicMock();listener.accept.return_value=(connection,None)
        with self.assertRaises(ValueError):h.transfer_lease(listener,42,123)
        peer.sendmsg.assert_not_called()


class Lifecycle(unittest.TestCase):
    setUp = Evidence.setUp
    # Exercise orchestration with fake observations and fake service calls only.
    def test_watchdog_is_armed_before_phases_and_services_are_unchanged(self):
        self.pending.unlink()
        # execute must reserve a new UUID, independently of this fixture's old run.
        fresh='22222222-2222-4222-8222-222222222222'
        args=types.SimpleNamespace(run_id=fresh,mode='ram',baseline_s=600,pressure_s=600,
             recovery_s=600,cpu_percent=50,ram_mib=8192,profile_sha='a'*64,
             coordination_ref='reviewed-window',global_preflight=[],canonical_preflight={})
        events=[]
        def cmd(*argv):
            events.append(('command',argv))
            return 'active' if argv[:2] == ('systemctl','is-active') else ''
        def observe(*_,**__):events.append(('observe',None))
        admission={'limits':{},'identity':{'boot_id':'known','device':1},'cpus':list(range(32))}
        with patch.object(h,'plan',return_value=admission),patch.object(h,'properties',return_value={'Id':h.names(fresh)[0],'MainPID':str(os.getpid())}),patch.object(h,'verify_limits'),patch.object(h.shared,'read_profile',return_value={}),patch.object(h,'command',side_effect=cmd),patch.object(h,'observe',side_effect=observe),patch.object(h,'start_payload'),patch.object(h,'guard'),patch.object(h,'service_identity',return_value={'app':'unchanged'}):
            h.execute(args)
        self.assertEqual(events[0][0],'command');self.assertIn('--on-active=2190s',events[0][1])
        result=parse_run_directory(self.root/fresh)
        self.assertEqual((result.scenario,result.target_id,result.status),('ram_pressure','s3.host','done'))
        self.assertFalse(self.pending.exists())
        phases=[json.loads(l) for l in (self.root/fresh/'phases.ndjson').read_text().splitlines()]
        self.assertEqual([p['phase'] for p in phases],['baseline','ramp','fault','release','recovery'])
        self.assertTrue(all(p['complete'] for p in phases))

    def test_dead_supervisor_load_stops_before_lease_reacquisition(self):
        events=[]
        def acquire(**kwargs):
            events.append('lock')
            self.assertEqual(kwargs,{'wait_s':15})
            return nullcontext(42)
        with patch.object(h,'properties',return_value={'MainPID':'0'}),patch.object(h,'stop_payload',side_effect=lambda _:events.append('stop_owned_load')),patch.object(h,'scenario_lock',side_effect=acquire),patch.object(h,'cleanup_locked',side_effect=lambda _:events.append('finalize')):
            h.recover(UUID)
        self.assertEqual(events,['stop_owned_load','lock','finalize'])

    def test_recovery_never_stops_load_of_live_supervisor_before_lock(self):
        with patch.object(h,'properties',return_value={'MainPID':'123'}),patch.object(h,'stop_payload') as stop,patch.object(h,'scenario_lock',side_effect=BlockingIOError()),self.assertRaises(BlockingIOError):
            h.recover(UUID)
        stop.assert_not_called()


if __name__ == '__main__':unittest.main()
