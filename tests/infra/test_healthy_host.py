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
                                profile_sha=h.digest(self.asset),run_id=run_id,global_preflight=[{'host':v[0],'findings':[],'utc':datetime.now(timezone.utc).isoformat()} for v in h.HOSTS.values()])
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
                                        run_id=run_id,profile_sha=h.digest(self.asset),global_preflight=[{'host':v[0],'findings':[],'utc':datetime.now(timezone.utc).isoformat()} for v in h.HOSTS.values()]))
        self.assertFalse((self.root/run_id).exists())

    def test_known_fault_timers_and_core_restart_jobs_are_conflicts(self):
        for first,jobs in (('aiops-disk-experiment.timer loaded active waiting job',''),
                           ('','123 docker.service restart running')):
            with patch.object(h,'command',side_effect=[first,jobs]),patch.object(Path,'iterdir',return_value=iter([])), \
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
