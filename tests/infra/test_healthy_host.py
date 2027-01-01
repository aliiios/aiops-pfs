"""Passive collector and M2 handoff tests; all server/network operations mocked."""
import argparse
from datetime import datetime,timezone,timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4
from infra.ansible.files import healthy_host as h
from infra.ansible.files import healthy_host_handoff as handoff
from data.datasets.run_importer import parse_run_directory


def profile():
    return {'contract':{'schema_version':1,'aggregation':{'window_s':60,'expected_samples':4,'minimum_samples':3},
            'prometheus':{'scrape_interval_s':15,'evaluation_interval_s':15},
            'metric_profiles':{'host':{'required_metrics':list(h.METRICS)}},
            'targets':[{'target_id':target,'hostname':host,'private_ip':ip,'metric_profile':'host'}
                       for target,(host,ip) in h.HOSTS.items()]},
            'rules':{'groups':[{'name':'aiops-host','interval':'15s','rules':[{'record':'aiops:'+m,'expr':'1'} for m in h.METRICS]}]}}


class CollectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.asset=self.root/'asset.json'
        self.asset.write_text(json.dumps(profile()))
        for name,value in (('ROOT',self.root),('ASSET',self.asset)):
            p=patch.object(h,name,value);p.start();self.addCleanup(p.stop)

    def collect(self,target='s1.host',problem=None):
        run_id=str(uuid4());run=self.root/run_id
        args=argparse.Namespace(target=target,duration_s=900,coordination_ref='approved-window-ref',
                                profile_sha=h.digest(self.asset),run_id=run_id,global_preflight=[{'host':v[0],'horizon_s':1020,'findings':[],'utc':datetime.now(timezone.utc).isoformat()} for v in h.HOSTS.values()])
        clock=[0];base=datetime(2026,12,29,tzinfo=timezone.utc)
        def utc():return (base+timedelta(seconds=clock[0])).isoformat().replace('+00:00','Z')
        def sleep(seconds):clock[0]+=seconds
        def guard(*_):
            if problem and clock[0]>=15:raise problem
            h.append(run/'conflict-checks.ndjson',{'utc':utc(),'findings':[]})
        with patch.object(h,'supervisor',return_value={'KillMode':'control-group'}),patch.object(h,'command',return_value=h.HOSTS[target][0]),patch.object(h.os.path,'ismount',return_value=True), \
             patch.object(h,'conflicts',return_value=[]),patch.object(h,'host_identity',return_value={'boot_id':'boot','device':1}), \
             patch.object(h,'raw_sample',side_effect=lambda _: {'utc':utc(),'lines':[]}),patch.object(h,'guard',side_effect=guard), \
             patch.object(h,'utc',side_effect=utc),patch.object(h.time,'monotonic',side_effect=lambda:clock[0]), \
             patch.object(h.time,'sleep',side_effect=sleep):
            if problem:
                with self.assertRaises(type(problem)):h.collect(args)
            else:h.collect(args)
            before=(run/'run.finished.ndjson').read_bytes()
            h.finish_locked(run,143,'repeat stop-post')
            self.assertEqual((run/'run.finished.ndjson').read_bytes(),before)
        return run

    def test_all_three_targets_complete_without_partitions_and_parse_in_m2(self):
        for target in h.HOSTS:
            with self.subTest(target=target):
                run=self.collect(target)
                record=parse_run_directory(run);self.assertEqual(record.target_id,target)
                self.assertEqual(record.status,'done')
                metadata=json.loads((run/'run.finished.ndjson').read_text())
                self.assertEqual(metadata['duration_s'],900)
                config=json.loads((run/'config.json').read_text())
                self.assertFalse(config['labels_assigned']);self.assertFalse(config['partitions_assigned'])
                self.assertTrue(config['observation_only'])
                self.assertEqual(h.digest(run/'config.json'),record.config_hash)
                handoff.validate_bundle(run)

    def test_fault_and_signal_publish_only_aborted_records(self):
        for failure in (ValueError('conflict'),InterruptedError('TERM')):
            run=self.collect(problem=failure)
            self.assertEqual(parse_run_directory(run).status,'aborted')
            self.assertNotEqual(json.loads((run/'run.finished.ndjson').read_text())['exit_code'],0)

    def test_completion_is_invisible_until_atomic_rename_and_never_replaced(self):
        run=self.root/str(uuid4());run.mkdir()
        h.atomic(run/'run.started.ndjson',{'run_id':run.name,'start_utc':'2026-01-01T00:00:00Z','config_hash':'a'*64})
        actual=h.os.replace;renames=[]
        def replace(source,destination):
            if destination==run/'run.finished.ndjson':
                self.assertFalse(destination.exists());self.assertEqual(json.loads(Path(source).read_text())['status'],'completed')
                renames.append(destination)
            return actual(source,destination)
        with patch.object(h.os,'replace',side_effect=replace):
            h.finish_locked(run,0,'verified')
            h.finish_locked(run,143,'duplicate')
        self.assertEqual(len(renames),1)

    def test_profile_hash_and_sampling_contract_are_enforced(self):
        with self.assertRaises(ValueError):h.read_profile(self.asset,'wrong')
        p=profile();p['contract']['aggregation']['expected_samples']=1
        self.asset.write_text(json.dumps(p))
        with self.assertRaises(ValueError):h.read_profile(self.asset,h.digest(self.asset))

    def test_preflight_conflict_creates_no_run_or_service_changes(self):
        run_id=str(uuid4())
        with patch.object(h,'supervisor',return_value={}),patch.object(h,'command',return_value='node0'),patch.object(h.os.path,'ismount',return_value=True), \
             patch.object(h,'conflicts',return_value=[{'unit':'fault'}]),self.assertRaises(ValueError):
            h.collect(argparse.Namespace(target='s1.host',duration_s=900,coordination_ref='window',
                                        run_id=run_id,profile_sha=h.digest(self.asset),global_preflight=[{'host':v[0],'horizon_s':1020,'findings':[],'utc':datetime.now(timezone.utc).isoformat()} for v in h.HOSTS.values()]))
        self.assertFalse((self.root/run_id).exists())

    def test_known_fault_timers_and_core_restart_jobs_are_conflicts(self):
        for first,jobs in (('aiops-disk-experiment.timer loaded active waiting job',''),
                           ('','123 docker.service restart running')):
            def command(*args):
                return first if 'list-units' in args else jobs
            with patch.object(h,'command',side_effect=command), \
                 patch.object(h,'unit_properties',side_effect=ValueError('uncertain')), \
                 patch.object(Path,'iterdir',return_value=iter([])), \
                 patch.object(Path,'exists',return_value=False),patch.object(Path,'is_file',return_value=False), \
                 patch.object(Path,'is_dir',return_value=False):
                self.assertTrue(h.conflicts())

    def test_tampered_bundle_is_rejected_before_prometheus_queries(self):
        run=self.collect()
        (run/'config.json').write_text('{}')
        with patch.object(handoff,'retrieve') as retrieve,self.assertRaises((ValueError,KeyError)):
            handoff.prepare(run)
        retrieve.assert_not_called()

    def test_handoff_uses_actual_samples_and_leaves_qualification_pending(self):
        run=self.collect();record,source=handoff.validate_bundle(run)
        start=record.start_utc.timestamp();end=record.end_utc.timestamp()
        response={'host_groups':[{'interval':15,'rules':[{'name':'aiops:'+m,'query':'1','health':'ok'} for m in h.METRICS]}],
                  'samples':{m:[{'metric':{'__name__':'aiops:'+m,'target_id':record.target_id},
                                   'values':[[t,'1'] for t in range(int(start)+15,int(end)+1,15)]}] for m in h.METRICS}}
        result=handoff.assess(record,source,response)
        self.assertTrue(result['technical_coverage_pass']);self.assertFalse(result['qualified'])
        self.assertFalse(result['labels_assigned']);self.assertFalse(result['partitions_assigned'])
        response['samples']['disk_pct']=[]
        self.assertFalse(handoff.assess(record,source,response)['technical_coverage_pass'])
        response['samples']['cpu_pct'][0]['metric']['target_id']='s3.lab-api'
        with self.assertRaises(ValueError):handoff.assess(record,source,response)

    def test_passive_collection_contains_no_load_or_service_mutation_commands(self):
        text=Path(h.__file__).read_text()
        self.assertNotIn("'docker'",text)
        self.assertNotIn("'systemctl','start'",text)
        self.assertNotIn("'systemctl','stop'",text)

    def test_raw_exporter_evidence_requires_families_for_every_host_metric(self):
        import io
        lines=['node_cpu_seconds_total{cpu="0",mode="idle"} 100',
               'node_memory_MemAvailable_bytes 100','node_memory_MemTotal_bytes 200',
               'node_filesystem_size_bytes{mountpoint="/srv/aiops"} 1000',
               'node_filesystem_avail_bytes{mountpoint="/srv/aiops"} 900','node_boot_time_seconds 1']
        lines += [name+'{device="enp6s0f0"} 0' for name in ('node_network_receive_bytes_total',
                  'node_network_transmit_bytes_total','node_network_receive_errs_total','node_network_transmit_errs_total')]
        with patch.object(h.urllib.request,'urlopen',return_value=io.BytesIO(('\n'.join(lines)).encode())):
            self.assertEqual(len(h.raw_sample('s1.host')['lines']),10)
        with patch.object(h.urllib.request,'urlopen',return_value=io.BytesIO(b'node_boot_time_seconds 1\n')),self.assertRaises(ValueError):
            h.raw_sample('s1.host')

    def test_handoff_is_checksummed_and_never_rewrites_terminal_evidence(self):
        run=self.collect();record,_=handoff.validate_bundle(run)
        before=(run/'run.finished.ndjson').read_bytes()
        start=record.start_utc.timestamp();end=record.end_utc.timestamp()
        response={'host_groups':[{'interval':15,'rules':[{'name':'aiops:'+m,'query':'1','health':'ok'} for m in h.METRICS]}],
                  'samples':{m:[{'metric':{'__name__':'aiops:'+m,'target_id':record.target_id},
                                   'values':[[t,'1'] for t in range(int(start)+15,int(end)+1,15)]}] for m in h.METRICS}}
        with patch.object(handoff,'retrieve',return_value=response) as retrieve:
            result=handoff.prepare(run)
            self.assertTrue(result['technical_handoff_pass']);self.assertFalse(result['qualified'])
            self.assertTrue((run/'SHA256SUMS').exists())
            with self.assertRaises(ValueError):handoff.prepare(run)
            retrieve.assert_called_once()
        self.assertEqual((run/'run.finished.ndjson').read_bytes(),before)

    def test_supervision_and_missing_global_window_are_required(self):
        with patch.object(h,'command',return_value='LoadState=loaded\nMainPID=0\nKillMode=control-group'),self.assertRaises(ValueError):
            h.supervisor(str(uuid4()))
        args=argparse.Namespace(target='s1.host',duration_s=900,coordination_ref='window',global_preflight=None)
        with self.assertRaises(ValueError):h.collect(args)

    def test_trusted_s1_destination_passed_as_one_ssh_argument(self):
        run=self.collect();record,_=handoff.validate_bundle(run)
        with patch.object(handoff.subprocess,'check_output',return_value='{}') as ssh:
            handoff.retrieve(record,'rssp@node-0')
        argv=ssh.call_args.args[0]
        self.assertEqual(argv[-2:],['rssp@node-0','python3 -'])
        self.assertIn('StrictHostKeyChecking=yes',argv)
        for destination in ('-oProxyCommand=bad','node0 extra','user@host;bad',''):
            with patch.object(handoff.subprocess,'check_output') as ssh,self.assertRaises(ValueError):
                handoff.retrieve(record,destination)
            ssh.assert_not_called()

    def test_fetch_reservation_rejects_archives_partial_files_and_symlinks(self):
        for kind in ('directory','file','symlink'):
            root=self.root/str(uuid4())
            if kind=='directory':root.mkdir();(root/'config.json').write_text('archived')
            elif kind=='file':root.write_text('preserve')
            else:root.symlink_to(self.root/'absent')
            with self.subTest(kind=kind),self.assertRaises(FileExistsError):handoff.reserve_destination(root)
            if kind=='directory':self.assertEqual((root/'config.json').read_text(),'archived')
            elif kind=='file':self.assertEqual(root.read_text(),'preserve')
            else:self.assertTrue(root.is_symlink())
        root=self.root/str(uuid4());handoff.reserve_destination(root)
        with self.assertRaises(FileExistsError):handoff.reserve_destination(root)
        with self.assertRaises(FileExistsError):handoff.reserve_destination(root)  # Retry must choose a fresh parent.
        fresh=self.root/'retry'/root.name;handoff.reserve_destination(fresh)
        self.assertEqual(fresh.stat().st_mode & 0o777,0o700)

    def test_fetch_playbook_reserves_destination_before_fetch(self):
        text=(Path(__file__).resolve().parents[2]/'infra/ansible/fetch-healthy-host.yml').read_text()
        self.assertLess(text.index('--reserve-only'),text.index('ansible.builtin.fetch:'))
        self.assertIn('delegate_to: localhost',text)
        self.assertIn('become: false',text)


class AdmissionGuardTests(unittest.TestCase):
    """Replay measured node state; no live commands, faults or history changes."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.fixtures = json.loads((Path(__file__).with_name('fixtures') /
                                   'healthy-host-preflight-20261229.json').read_text())

    def systemd(self, units, horizon=3720, jobs='', remaining=7200, idle=True, empty=True):
        inventory = '\n'.join(' '.join([u, p['LoadState'], p['ActiveState'], p['SubState'],
                                      'shutdown description ignored']) for u, p in units.items())
        def command(*args):
            return inventory if 'list-units' in args else jobs
        with patch.object(h, 'command', side_effect=command), \
             patch.object(h, 'unit_properties', side_effect=lambda u: units[u]), \
             patch.object(h, 'idle_shutdown_waiter', return_value=idle), \
             patch.object(h, 'cgroup_empty', return_value=empty), \
             patch.object(h, 'timer_remaining', side_effect=remaining if callable(remaining) else (lambda _: remaining)), \
             patch.object(Path, 'read_bytes', return_value=b'/usr/bin/python3\0waiter\0'):
            return h.systemd_conflicts(horizon)

    def unit(self, name, active='active', sub='running', **extra):
        return {'Id': name, 'LoadState': 'loaded', 'ActiveState': active, 'SubState': sub,
                'MainPID': '123', 'ControlGroup': '', **extra}

    def test_all_three_live_preflights_admit_idle_services_and_future_timers(self):
        for host, receipt in self.fixtures.items():
            with self.subTest(host=host):
                def remaining(unit):
                    due = datetime.strptime(receipt['timer_schedules'][unit], '%a %Y-%m-%d %H:%M:%S CST').replace(tzinfo=timezone(timedelta(hours=-6)))
                    return (due - datetime.fromisoformat(receipt['observed_utc'])).total_seconds()
                self.assertEqual(self.systemd(receipt['units'], remaining=remaining), [])
                for name in ('finalrd.service', 'systemd-update-utmp.service'):
                    self.assertFalse(h.conflict_name(name))

    def timer_transition(self, timer, trigger, *, loaded='loaded', triggers=True):
        inventory = timer + ' loaded active waiting ordinary background timer'
        fields = self.unit(timer, sub='running', LoadState=loaded)
        if triggers:
            fields['Triggers'] = trigger
        with patch.object(h, 'command', side_effect=[inventory, '']), \
             patch.object(h, 'unit_properties', return_value=fields):
            return h.systemd_conflicts(3720)

    def test_live_ordinary_timer_transitions_do_not_become_uncertain_conflicts(self):
        for host, timer, trigger in [
                ('node0', 'aiops-m2-replication.timer', 'aiops-m2-replication.service'),
                ('node2', 'sysstat-collect.timer', 'sysstat-collect.service')]:
            with self.subTest(host=host):
                self.assertEqual(self.timer_transition(timer, trigger), [])
        # Node1's already completed observation needs no replay or exception.
        self.assertEqual(self.systemd(self.fixtures['node1']['units']), [])

    def test_timer_transition_cannot_hide_named_or_triggered_conflict(self):
        for timer, trigger in [('apt-daily.timer', 'apt-daily.service'),
                               ('ordinary.timer', 'aiops-disk-experiment.service')]:
            with self.subTest(timer=timer):
                self.assertEqual(self.timer_transition(timer, trigger)[0]['reason'],
                                 'inspection_uncertain')

    def test_ordinary_timer_unknown_trigger_load_and_failed_inspection_still_block(self):
        for options in ({'triggers': False}, {'loaded': 'not-found'}):
            with self.subTest(options=options):
                self.assertEqual(self.timer_transition('sysstat-collect.timer',
                    'sysstat-collect.service', **options)[0]['reason'], 'inspection_uncertain')
        with patch.object(h, 'command', side_effect=[
                'sysstat-collect.timer loaded active waiting description', '']), \
             patch.object(h, 'unit_properties', side_effect=PermissionError('unreadable')):
            self.assertEqual(h.systemd_conflicts(3720)[0]['reason'], 'inspection_uncertain')

    def test_active_faults_and_active_exited_fault_state_still_block(self):
        for active, sub in [('active', 'running'), ('active', 'exited'),
                            ('activating', 'start'), ('deactivating', 'stop')]:
            name = 'aiops-container-failure.service'
            with self.subTest(active=active, sub=sub):
                result = self.systemd({name: self.unit(name, active, sub)})
                self.assertEqual(result[0]['reason'], 'active_workload')

    def test_slice_requires_verified_empty_cgroup(self):
        name = r'system-aiops\x2dcontainer\x2dfailure.slice'
        self.assertTrue(h.conflict_name(name))
        unit = self.unit(name, sub='active', ControlGroup='/slice', TasksCurrent='0')
        self.assertEqual(self.systemd({name: unit}), [])
        self.assertTrue(self.systemd({name: unit}, empty=False))
        del unit['ControlGroup']
        self.assertTrue(self.systemd({name: unit}))

    def test_future_waiting_timer_admits_but_due_overdue_and_boundary_block(self):
        units = self.fixtures['node0']['units']
        for remaining, blocked in [(7200, False), (3721, False), (3720, True), (1, True), (-1, True)]:
            with self.subTest(remaining=remaining):
                self.assertEqual(bool(self.systemd(units, remaining=remaining)), blocked)

    def test_timer_trigger_activity_unknown_state_and_missing_deadline_block(self):
        timer = 'apt-daily.timer'
        trigger = 'apt-daily.service'
        for state in ['active', 'activating', 'deactivating', 'unknown']:
            units = {timer:self.unit(timer, sub='waiting', Triggers=trigger),
                     trigger:self.unit(trigger, active=state)}
            self.assertTrue(self.systemd(units))
        self.assertTrue(self.systemd({timer:self.unit(timer, sub='waiting')}))
        units = {timer:self.unit(timer, sub='waiting', Triggers=trigger),
                 trigger:self.unit(trigger, 'inactive', 'dead', MainPID='0')}
        def unreadable(_):raise ValueError('no deadline')
        self.assertEqual(self.systemd(units, remaining=unreadable)[0]['reason'], 'inspection_uncertain')

    def test_unknown_timer_name_cannot_hide_fault_trigger(self):
        timer = 'innocuous.timer'
        trigger = 'aiops-disk-experiment.service'
        units = {timer:self.unit(timer, sub='waiting', Triggers=trigger),
                 trigger:self.unit(trigger, 'inactive', 'dead', MainPID='0')}
        self.assertEqual(self.systemd(units), [])
        self.assertTrue(self.systemd(units, remaining=1))
        units[trigger]['ActiveState'] = 'active'
        units[trigger]['SubState'] = 'running'
        self.assertTrue(self.systemd(units))

    def test_idle_waiter_rejection_and_queued_jobs_block(self):
        self.assertTrue(self.systemd(self.fixtures['node1']['units'], idle=False))
        for job in ['123 docker.service restart running',
                    '321 apt-daily.service start waiting',
                    '432 aiops-container-failure.service start waiting',
                    '555 unattended-upgrades.service restart waiting']:
            with self.subTest(job=job):
                result = self.systemd({}, jobs=job)
                self.assertEqual(result[0]['unit'], job.split()[1])
                self.assertEqual(result[0]['reason'], 'queued_job')

    def test_inspection_failure_and_malformed_inventory_fail_closed(self):
        name = 'cpu-pressure.service'
        inventory = name+' loaded active running description'
        with patch.object(h, 'command', side_effect=[inventory, '']), \
             patch.object(h, 'unit_properties', side_effect=PermissionError('unreadable')):
            self.assertEqual(h.systemd_conflicts(3720)[0]['reason'], 'inspection_uncertain')
        for units, jobs in [('malformed', ''), ('', 'unparseable job')]:
            with patch.object(h, 'command', side_effect=[units, jobs]), self.assertRaises(ValueError):
                h.systemd_conflicts(3720)
        with patch.object(h, 'command', side_effect=TimeoutError('timeout')), self.assertRaises(TimeoutError):
            h.systemd_conflicts(3720)

    def test_numeric_timer_clocks_use_earliest_deadline_and_fail_closed(self):
        for clocks, expected in [('t 10000000000\nt 0', 9000),
                                 ('t 0\nt 600000000', 100),
                                 ('t 10000000000\nt 600000000', 100)]:
            with patch.object(h, 'command', side_effect=['o "/org/freedesktop/systemd1/unit/apt_2etimer"', clocks]), \
                 patch.object(h.time, 'time', return_value=1000), \
                 patch.object(h.time, 'clock_gettime', return_value=500):
                self.assertEqual(h.timer_remaining('apt.timer'), expected)
        for output in ['t 0\nt 0', 't 0\nt 18446744073709551615', 't 1', 's 12\nt 0',
                       't -1\nt 0', 't 18446744073709551616\nt 0']:
            with patch.object(h, 'command', side_effect=['o "/org/freedesktop/systemd1/unit/x"', output]), \
                 self.assertRaises(ValueError):h.timer_remaining('x.timer')

    def test_cgroup_requires_zero_recursive_population_tasks_and_processes(self):
        cg = self.root/'cgroups';slice_path = cg/'slice';slice_path.mkdir(parents=True)
        (slice_path/'cgroup.events').write_text('populated 0\nfrozen 0\n')
        (slice_path/'cgroup.procs').write_text('')
        props = {'ControlGroup':'/slice', 'TasksCurrent':'0'}
        with patch.object(h, 'CGROUP', cg):
            self.assertTrue(h.cgroup_empty(props))
            self.assertFalse(h.cgroup_empty({**props, 'MainPID':'123'}))
            self.assertFalse(h.cgroup_empty({'ControlGroup':''}))
            (slice_path/'cgroup.events').write_text('populated 1\nfrozen 0\n')
            self.assertFalse(h.cgroup_empty(props))
            (slice_path/'cgroup.events').write_text('populated 0\n')
            (slice_path/'cgroup.procs').write_text('123\n')
            self.assertFalse(h.cgroup_empty(props))
            (slice_path/'cgroup.procs').write_text('')
            self.assertFalse(h.cgroup_empty({**props, 'TasksCurrent':'1'}))
            with self.assertRaises(ValueError):h.cgroup_empty({**props, 'ControlGroup':'/../escape'})
            (slice_path/'cgroup.events').unlink()
            with self.assertRaises(FileNotFoundError):h.cgroup_empty(props)

    def test_only_supervised_trusted_shutdown_waiter_is_idle(self):
        proc = self.root/'proc';process = proc/'1503';process.mkdir(parents=True)
        (process/'exe').symlink_to('/usr/bin/python3')
        cg = self.root/'cgroup';group = cg/'system.slice/unattended-upgrades.service'
        group.mkdir(parents=True);(group/'cgroup.procs').write_text('1503\n')
        script = self.root/'unattended-upgrade-shutdown';script.touch(mode=0o644)
        fields = self.unit('unattended-upgrades.service', MainPID='1503',
                           ControlGroup='/system.slice/unattended-upgrades.service')
        argv = ['/usr/bin/python3', str(script), '--wait-for-signal']
        original = Path.stat
        def stat(path, *args, **kwargs):
            result = original(path, *args, **kwargs)
            if path in (process, script):
                values = list(result);values[4] = 0
                return h.os.stat_result(values)
            return result
        with patch.object(h, 'PROC', proc), patch.object(h, 'CGROUP', cg), \
             patch.object(h, 'SHUTDOWN_WAITER', script), patch.object(h, 'unit_properties', return_value=fields), \
             patch.object(Path, 'stat', stat):
            self.assertTrue(h.idle_shutdown_waiter(1503, argv))
            self.assertFalse(h.idle_shutdown_waiter(1503, argv+['extra']))
            self.assertFalse(h.idle_shutdown_waiter(123, argv))
            (group/'cgroup.procs').write_text('1503\n2222\n')
            self.assertFalse(h.idle_shutdown_waiter(1503, argv))
            (group/'cgroup.procs').write_text('1503\n')
            script.chmod(0o666)
            self.assertFalse(h.idle_shutdown_waiter(1503, argv))

    def test_process_faults_and_ambiguous_waiters_block_without_logging_arguments(self):
        proc = self.root/'proc';proc.mkdir()
        for pid, argv in [(123, b'python3\0cpu_pressure.py\0'),
                          (1503, b'/usr/bin/python3\0/usr/share/unattended-upgrades/unattended-upgrade-shutdown\0--wait-for-signal\0')]:
            p = proc/str(pid);p.mkdir();(p/'cmdline').write_bytes(argv)
        with patch.object(h, 'PROC', proc), patch.object(h, 'RUNS', self.root/'absent'), \
             patch.object(h, 'PENDING', ()), patch.object(h, 'systemd_conflicts', side_effect=lambda _: []), \
             patch.object(h, 'idle_shutdown_waiter', side_effect=lambda p, _:p==1503), \
             patch.object(Path, 'exists', return_value=False), patch.object(Path, 'is_file', return_value=False):
            result = h.conflicts(3720)
            self.assertEqual([f['pid'] for f in result], [123])
            self.assertNotIn('cpu_pressure.py', json.dumps(result))
            with patch.object(h, 'idle_shutdown_waiter', side_effect=PermissionError('unknown')):
                self.assertEqual(len(h.conflicts(3720)), 2)

    def test_legacy_uuid_still_blocks_without_writes(self):
        runs = self.root/'runs';run = runs/'ad39e3fc-4a61-4342-9b0b-4b6a662692b5'
        run.mkdir(parents=True);old = run/'run.ndjson';old.write_bytes(b'{"scenario":"healthy_low","status":"done"}\n')
        before = old.read_bytes();mtime = old.stat().st_mtime_ns
        with patch.object(h, 'RUNS', runs), patch.object(h, 'PROC', self.root/'empty-proc'), \
             patch.object(h, 'PENDING', ()), patch.object(h, 'CRON_DIRS', ()), \
             patch.object(h, 'CRONTAB', self.root/'no-crontab'), \
             patch.object(h, 'systemd_conflicts', side_effect=lambda _: []):
            (self.root/'empty-proc').mkdir()
            result = h.conflicts(3720)
        self.assertIn({'surface':'unresolved_run','run_id':run.name}, result)
        self.assertEqual(old.read_bytes(), before);self.assertEqual(old.stat().st_mtime_ns, mtime)
        self.assertEqual([p.name for p in run.iterdir()], ['run.ndjson'])

    def test_short_or_legacy_probe_horizon_cannot_admit_long_collection(self):
        for horizon in [None, 1020, 3719]:
            probes = [{'host':v[0], 'utc':h.utc(), 'findings':[]} for v in h.HOSTS.values()]
            if horizon is not None:
                for p in probes:p['horizon_s'] = horizon
            args = argparse.Namespace(target='s1.host', duration_s=3600, coordination_ref='reviewed', global_preflight=probes)
            with self.subTest(horizon=horizon), self.assertRaises(ValueError):h.collect(args)
        text = (Path(h.__file__).parents[1]/'collect-healthy-host.yml').read_text()
        self.assertIn('probe --duration-s {{ healthy_duration_s | int }}', text)


    def test_inactive_shutdown_targets_and_absent_service_are_not_workloads(self):
        # These three states were confirmed identically on the shared host baseline.
        units = {'iscsi-shutdown.service':self.unit('iscsi-shutdown.service', 'inactive', 'dead',
                                                   MainPID='0', LoadState='not-found'),
                 'shutdown.target':self.unit('shutdown.target', 'inactive', 'dead'),
                 'soft-reboot.target':self.unit('soft-reboot.target', 'inactive', 'dead')}
        for unit in ['shutdown.target', 'soft-reboot.target']:
            units[unit].pop('MainPID');units[unit].pop('ControlGroup')
        self.assertEqual(self.systemd(units), [])
        units['shutdown.target']['ActiveState'] = 'activating'
        units['shutdown.target']['SubState'] = 'start'
        self.assertTrue(self.systemd(units))
        units['iscsi-shutdown.service']['ActiveState'] = 'active'
        self.assertTrue(self.systemd(units))

    def test_inactive_timer_has_no_cgroup_but_trigger_must_be_idle(self):
        name = 'apt-daily.timer';trigger = 'apt-daily.service'
        timer = self.unit(name, 'inactive', 'dead', Triggers=trigger)
        timer.pop('MainPID');timer.pop('ControlGroup')
        units = {name:timer, trigger:self.unit(trigger, 'inactive', 'dead', MainPID='0')}
        self.assertEqual(self.systemd(units), [])
        units[trigger]['ActiveState'] = 'active'
        units[trigger]['SubState'] = 'running'
        self.assertTrue(self.systemd(units))
