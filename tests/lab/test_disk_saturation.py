"""Offline bounded writes and orchestration safety, without production access."""
import json
import subprocess

import yaml
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from lab.scenarios import disk_saturation as d


class DiskTests(unittest.TestCase):
    def test_staging_validation_has_boolean_changed_when_and_covers_all_wrappers(self):
        repo=Path(__file__).resolve().parents[2]
        tasks=yaml.safe_load((repo/'infra/ansible/deploy-scenarios.yml').read_text())[0]['tasks']
        validation=next(t for t in tasks if t['name']=='Validate runner syntax')
        deployment=next(t for t in tasks if t['name']=='Deploy scenario files')
        wrappers={Path(item['dest']).name for item in deployment['loop'] if item['dest'].endswith('.sh')}
        self.assertIs(validation['changed_when'],False)
        self.assertEqual(set(validation['loop']),wrappers)
        self.assertEqual(len(validation['loop']),len(wrappers))
        self.assertIn('run-disk-saturation.sh',validation['loop'])

    def test_staging_wrapper_checks_parse_without_executing_scenarios(self):
        repo=Path(__file__).resolve().parents[2]
        tasks=yaml.safe_load((repo/'infra/ansible/deploy-scenarios.yml').read_text())[0]['tasks']
        validation=next(t for t in tasks if t['name']=='Validate runner syntax')
        self.assertEqual(validation['ansible.builtin.command']['cmd'],
                         'bash -n /srv/aiops/project/lab/scenarios/{{ item }}')
        for item in validation['loop']:
            with self.subTest(wrapper=item):
                subprocess.run(['bash','-n',str(repo/'lab/scenarios'/item)],check=True,timeout=10)

    def test_current_node_capacity_supports_signal_not_threshold_crossing(self):
        s={'size_bytes':471415693312,'available_bytes':445587951616,'disk_pct':5.4787615394}
        amount,reserve=d.budget(s,6144,1800)
        self.assertEqual(amount,6144*d.MIB)
        self.assertGreater(100*amount/s['size_bytes'],1)
        self.assertLess(100*amount/s['size_bytes'],2)
        self.assertGreater(s['available_bytes']-amount,reserve)
        with self.assertRaises(ValueError):d.budget(s,8192,1800,80.5)

    def test_threshold_crossing_permitted_only_within_every_budget(self):
        size=100*1024*d.MIB
        s={'size_bytes':size,'available_bytes':.21*size,'disk_pct':79}
        amount,reserve=d.budget(s,2048,900,80.5)
        self.assertAlmostEqual(100*amount/size,1.5)
        self.assertGreater(s['available_bytes']-amount,reserve)
        for target in (83,float('nan'),float('inf'),70):
            with self.subTest(target=target),self.assertRaises((ValueError,OverflowError)):
                d.budget(s,2048,900,target)

    def test_rejects_rate_capacity_duration_and_negligible_signal(self):
        s={'size_bytes':500*1024*d.MIB,'available_bytes':480*1024*d.MIB,'disk_pct':4}
        for cap,seconds in ((8193,1800),(256,1800),(6144,899),(8192,900)):
            with self.subTest(cap=cap,seconds=seconds),self.assertRaises(ValueError):
                d.budget(s,cap,seconds)
        low=dict(s,available_bytes=16*1024*d.MIB)
        with self.assertRaises(ValueError):d.budget(low,6144,1800)

    def test_owned_payload_cleanup_preserves_unrelated_files_and_rejects_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);(p/'evidence').write_text('preserve');(p/d.PAYLOAD).write_bytes(b'data')
            d.remove_payload(p);self.assertEqual((p/'evidence').read_text(),'preserve')
            (p/d.PAYLOAD).symlink_to(p/'evidence')
            with self.assertRaises(RuntimeError):d.remove_payload(p)
            self.assertEqual((p/'evidence').read_text(),'preserve')

    def test_partial_phases_preserve_utc_boundaries(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)
            with self.assertRaises(InterruptedError):
                d.phase(path,'fault',lambda:(_ for _ in ()).throw(InterruptedError()))
            record=json.loads((path/'phases.ndjson').read_text())
            self.assertFalse(record['complete']);self.assertTrue(record['start_utc'].endswith('Z'))
            self.assertGreaterEqual(record['end_utc'],record['start_utc'])

    def test_out_of_process_cleanup_resumes_prior_traffic_and_marks_interruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);run=root/'id';run.mkdir();pending=root/'pending.json'
            pending.write_text(json.dumps({'run_id':'id','traffic_was_active':True}))
            (run/d.PAYLOAD).write_bytes(b'payload')
            (run/'run.started.ndjson').write_text(json.dumps({'config_hash':'known','start_utc':d.utc()}))
            with patch.object(d,'ROOT',root),patch.object(d,'PENDING',pending),patch.object(d,'health'),patch.object(d,'command',return_value='') as cmd:
                d.cleanup_locked('id')
                cmd.assert_any_call('systemctl','start','aiops-traffic.service')
                self.assertFalse(pending.exists());self.assertFalse((run/d.PAYLOAD).exists())
                finish=json.loads((run/'run.finished.ndjson').read_text())
                self.assertEqual(finish['status'],'failed_or_interrupted')
                self.assertEqual(finish['config_hash'],'known')

    def test_failed_recovery_retains_pending_and_never_blesses_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);run=root/'id';run.mkdir();pending=root/'pending.json'
            pending.write_text(json.dumps({'run_id':'id','traffic_was_active':True}))
            with patch.object(d,'ROOT',root),patch.object(d,'PENDING',pending),patch.object(d,'command',return_value=''),patch.object(d,'health',side_effect=RuntimeError('down')):
                with self.assertRaises(RuntimeError):d.cleanup_locked('id')
                self.assertTrue(pending.exists())

    def test_cleanup_refuses_wrong_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'pending.json';p.write_text(json.dumps({'run_id':'other'}))
            with patch.object(d,'PENDING',p),self.assertRaises(RuntimeError):d.cleanup_locked('id')

    def test_progressive_real_small_writes_and_free_space_abort(self):
        with tempfile.TemporaryDirectory() as tmp:
            run=Path(tmp)
            with patch.object(d.time,'monotonic',side_effect=[0,1,2]),patch.object(d.time,'sleep'),patch.object(d,'MIB',16):
                d.progressive_write(run,32,100,1,lambda:{'available_bytes':1000,'disk_pct':10})
            self.assertEqual((run/d.PAYLOAD).read_bytes(),b'\0'*32)
            d.remove_payload(run)
            with patch.object(d.time,'monotonic',side_effect=[0,1]),patch.object(d.time,'sleep'):
                with self.assertRaises(RuntimeError):
                    d.progressive_write(run,32,100,1,lambda:{'available_bytes':110,'disk_pct':10})
            d.remove_payload(run)


class CompletionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.run=self.root/'id';self.run.mkdir()
        self.pending=self.root/'pending.json'
        self.pending.write_text(json.dumps({'run_id':'id','traffic_was_active':True}))
        (self.run/'run.started.ndjson').write_text(json.dumps({'config_hash':'a'*64,'start_utc':d.utc()}))
        self.finished=self.run/'run.finished.ndjson'
        for target,value in (('ROOT',self.root),('PENDING',self.pending)):
            patcher=patch.object(d,target,value);patcher.start();self.addCleanup(patcher.stop)
        self.cmd=patch.object(d,'command',return_value='');self.cmd.start();self.addCleanup(self.cmd.stop)

    def test_only_terminal_record_visible_after_cleanup_for_every_outcome(self):
        for code,status in ((0,'completed'),(1,'failed_or_interrupted'),(143,'failed_or_interrupted')):
            with self.subTest(code=code):
                self.pending.write_text(json.dumps({'run_id':'id','traffic_was_active':True}))
                self.finished.unlink(missing_ok=True)
                publications=[];actual=d.atomic
                def publish(path,data):
                    if path==self.finished:
                        self.assertFalse(self.finished.exists())
                        events=[json.loads(l)['event'] for l in (self.run/'timeline.ndjson').read_text().splitlines()]
                        self.assertEqual(events[-1],'cleanup_verified')
                        publications.append(data.copy())
                    actual(path,data)
                with patch.object(d,'health',side_effect=lambda:self.assertFalse(self.finished.exists())),patch.object(d,'atomic',side_effect=publish):
                    d.cleanup_locked('id',exit_code=code)
                    original=self.finished.read_bytes();inode=self.finished.stat().st_ino
                    d.cleanup_locked('id',exit_code=0 if code else 143)
                self.assertEqual(len(publications),1)
                self.assertEqual(json.loads(original)['status'],status)
                self.assertEqual(json.loads(original)['exit_code'],code)
                self.assertEqual(self.finished.read_bytes(),original)
                self.assertEqual(self.finished.stat().st_ino,inode)

    def test_cleanup_failure_exposes_no_terminal_record(self):
        with patch.object(d,'health',side_effect=RuntimeError('unhealthy')):
            with self.assertRaises(RuntimeError):d.cleanup_locked('id',exit_code=0)
        self.assertFalse(self.finished.exists());self.assertTrue(self.pending.exists())
        with patch.object(d,'health'):
            d.cleanup_locked('id')  # Supervisor knows only interruption after failed verification.
        self.assertEqual(json.loads(self.finished.read_text())['status'],'failed_or_interrupted')

    def test_restart_between_outcome_journal_and_publication_preserves_success(self):
        actual=d.atomic
        def stop_before_publish(path,data):
            if path==self.finished:raise InterruptedError('process stopped before rename')
            actual(path,data)
        with patch.object(d,'health'),patch.object(d,'atomic',side_effect=stop_before_publish):
            with self.assertRaises(InterruptedError):d.cleanup_locked('id',exit_code=0)
        self.assertFalse(self.finished.exists());self.assertTrue(self.pending.exists())
        with patch.object(d,'health'):d.cleanup_locked('id')
        self.assertEqual(json.loads(self.finished.read_text())['status'],'completed')

    def test_existing_final_record_is_never_replaced_with_pending_state(self):
        original={'run_id':'id','status':'completed','exit_code':0,'end_utc':'2026-12-28T16:00:00Z','config_hash':'a'*64}
        self.finished.write_text(json.dumps(original));before=self.finished.read_bytes()
        with patch.object(d,'health'):d.cleanup_locked('id',exit_code=143)
        self.assertEqual(self.finished.read_bytes(),before)

    def test_execute_success_failure_and_signal_publish_once_for_m2(self):
        from types import SimpleNamespace
        from uuid import uuid4
        from data.datasets.run_importer import parse_run_directory
        for outcome in ('success','failure','interruption'):
            with self.subTest(outcome=outcome):
                self.pending.unlink(missing_ok=True)
                run_id=str(uuid4());run=self.root/run_id;finished=run/'run.finished.ndjson'
                args=SimpleNamespace(run_id=run_id,max_mib=6144,growth_s=1800,
                                     recovery_s=600,target_pct=None,canonical_preflight=None)
                app={'State':{'Running':True},'HostConfig':{'NanoCpus':1000000000,'Memory':256*d.MIB},
                     'Id':'app-id','Image':'image-id'}
                def command(*cmd):
                    if cmd==('hostname','-s'):return 'node2'
                    if cmd[:2]==('docker','inspect'):
                        return json.dumps([app if cmd[2]==d.APP else {'State':{'Running':False,'ExitCode':0}}])
                    if cmd[:3]==('docker','image','inspect'):return json.dumps([{'Id':'k6-image'}])
                    return ''
                def phase(*_):
                    self.assertFalse(finished.exists())
                    if outcome=='failure':raise RuntimeError('phase failed')
                    if outcome=='interruption':raise InterruptedError('TERM')
                actual=d.atomic;visible=[]
                def atomic(path,data):
                    if path==finished:self.assertFalse(finished.exists())
                    actual(path,data)
                    if path==finished:
                        # Simulate M2 capturing the record as soon as it appears.
                        visible.append(json.loads(finished.read_text()))
                        self.assertEqual(parse_run_directory(run).run_id,run_id)
                with patch.object(d,'MOUNT',self.root),patch.object(d.os.path,'ismount',return_value=True), \
                     patch.object(d,'capacity',return_value={'size_bytes':100000,'available_bytes':90000,'disk_pct':10}), \
                     patch.object(d,'budget',return_value=(32,100)),patch.object(d,'sample'), \
                     patch.object(d,'phase',side_effect=phase),patch.object(d,'command',side_effect=command), \
                     patch.object(d,'health',side_effect=lambda:self.assertFalse(finished.exists())), \
                     patch.object(d.os,'sync'),patch.object(d,'atomic',side_effect=atomic):
                    if outcome=='success':d.execute(args)
                    else:
                        with self.assertRaises(InterruptedError if outcome=='interruption' else RuntimeError):
                            d.execute(args)
                    d.cleanup_locked(run_id)
                self.assertEqual(len(visible),1)
                self.assertEqual(visible[0]['status'],'completed' if outcome=='success' else 'failed_or_interrupted')
                self.assertEqual(visible[0]['exit_code'],{'success':0,'failure':1,'interruption':143}[outcome])

    def test_interruption_after_finish_before_pending_removal_freezes_all_evidence(self):
        for code in (0,1,143):
            with self.subTest(code=code):
                self.finished.unlink(missing_ok=True)
                self.pending.write_text(json.dumps({'run_id':'id','traffic_was_active':True}))
                (self.run/'config.json').write_text('{}')
                (self.run/'phases.ndjson').write_text('{"phase":"recovery","complete":true}\n')
                frozen={};actual_unlink=Path.unlink
                def interrupted_unlink(path,*args,**kwargs):
                    if path==self.pending:
                        self.assertTrue(self.finished.exists())
                        frozen.update({p.name:(p.read_bytes(),p.stat().st_mtime_ns,p.stat().st_ino)
                                       for p in self.run.iterdir() if p.is_file()})
                        raise InterruptedError('killed after terminal publication')
                    return actual_unlink(path,*args,**kwargs)
                with patch.object(d,'health'),patch.object(Path,'unlink',interrupted_unlink):
                    with self.assertRaises(InterruptedError):d.cleanup_locked('id',exit_code=code)
                self.assertTrue(self.pending.exists())
                for name in ('run.started.ndjson','run.finished.ndjson','config.json','timeline.ndjson'):
                    self.assertIn(name,frozen)
                with patch.object(d,'append',side_effect=AssertionError('published metadata is immutable')), \
                     patch.object(d,'command') as command,patch.object(d,'health') as health, \
                     patch.object(d,'remove_payload') as remove:
                    d.cleanup_locked('id')
                    d.cleanup_locked('id')
                    command.assert_not_called();health.assert_not_called();remove.assert_not_called()
                self.assertFalse(self.pending.exists())
                after={p.name:(p.read_bytes(),p.stat().st_mtime_ns,p.stat().st_ino)
                       for p in self.run.iterdir() if p.is_file()}
                self.assertEqual(after,frozen)
                self.assertEqual(json.loads(self.finished.read_text())['exit_code'],code)
