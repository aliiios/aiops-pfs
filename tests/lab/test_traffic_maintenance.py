"""Offline maintenance leases: no systemd, Docker, SSH or real traffic."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
import threading
import importlib.util
from dataclasses import asdict
from data.datasets.run_importer import parse_run_directory
import unittest
from unittest.mock import patch, Mock

from lab.k6 import maintenance as m

TOKEN = '11111111-1111-4111-8111-111111111111'
OTHER = '22222222-2222-4222-8222-222222222222'
RUN = '33333333-3333-4333-8333-333333333333'


class Maintenance(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name); self.state = self.root/'control'; self.state.mkdir(mode=0o700)
        self.runs = self.root/'runs'; self.runs.mkdir()
        for key,value in [('STATE',self.state),('LEASE',self.state/'lease.json'),
                          ('CURRENT',self.state/'current.json'),('RECONCILED',self.state/'reconciled.json'),('RELEASING',self.state/'releasing.json'),('RUNS',self.runs)]:
            p=patch.object(m,key,value);p.start();self.addCleanup(p.stop)
        self.proc=self.root/'proc';self.proc.mkdir()
        patch.object(m,'PROC',self.proc).start()
        self.boot=self.root/'boot';self.boot.write_text('boot-before')
        patch.object(m,'BOOT',self.boot).start()
        patch.object(m,'process_start',return_value='start').start()
        patch.object(m,'consumer',side_effect=lambda p:json.loads(json.dumps(asdict(parse_run_directory(p)),default=str))).start()
        self.command=patch.object(m,'command',side_effect=lambda *a:'enabled' if 'is-enabled' in a else 'active' if 'is-active' in a else '').start()
        self.addCleanup(patch.stopall)
        self.deadline=datetime.now(timezone.utc)+timedelta(seconds=1800)
        patch.object(m,'deadline_from_timer',return_value=self.deadline.timestamp()).start()

    def request(self, token=TOKEN):
        return m.request(token,self.deadline.isoformat())

    def terminal(self, run_id=RUN):
        p=self.runs/run_id;p.mkdir(exist_ok=True)
        (p/'run.started.ndjson').write_text(json.dumps({'run_id':run_id,'target_id':'s3.lab-api',
            'scenario':'healthy_variable','start_utc':'2026-12-30T20:00:00Z','status':'running',
            'config_hash':'unknown','expected_symptoms':[]}))
        (p/'run.finished.ndjson').write_text(json.dumps({'run_id':run_id,'status':'completed','exit_code':0,'end_utc':'2026-12-30T20:01:00Z','duration_s':60}))
        return p

    def test_current_run_is_never_signalled_and_successor_creates_no_evidence(self):
        self.assertEqual(m.admit(RUN,123),0)
        self.request()
        self.command.assert_any_call('systemctl','is-active',m.SERVICE)
        self.assertFalse(any('stop' in call.args for call in self.command.call_args_list))
        self.assertEqual(m.admit(OTHER,124),75)
        self.assertEqual(list(self.runs.iterdir()),[])
        p=self.terminal(); before={f.name:f.read_bytes() for f in p.iterdir()}
        m.complete(RUN,123)
        self.assertIsNone(m.read(m.CURRENT))
        self.assertEqual(before,{f.name:f.read_bytes() for f in p.iterdir()})
        self.assertEqual(m.admit(OTHER,124),75)

    def test_boundary_race_has_only_one_admission_or_hold(self):
        barrier=threading.Barrier(2);result=[]
        def arm():barrier.wait();self.request()
        def admit():barrier.wait();result.append(m.admit(RUN,123))
        a=threading.Thread(target=arm);b=threading.Thread(target=admit)
        a.start();b.start();a.join();b.join()
        self.assertIn(result[0],(0,75))
        self.assertEqual(m.admit(OTHER,124),75)
        current=m.read(m.CURRENT)
        self.assertTrue(current is None or current['run_id']==RUN)

    def test_missing_independent_timer_or_deadline_mismatch_never_closes_gate(self):
        with patch.object(m,'deadline_from_timer',side_effect=ValueError('not armed')):
            with self.assertRaises(ValueError):self.request()
        self.assertFalse(m.LEASE.exists())
        with patch.object(m,'deadline_from_timer',return_value=self.deadline.timestamp()+10):
            with self.assertRaises(ValueError):self.request()
        self.assertFalse(m.LEASE.exists())

    def test_expired_or_wrong_uuid_timer_cannot_release_another_lease(self):
        self.request();self.assertFalse(m.release(OTHER)['released'])
        with self.assertRaises(ValueError):self.request(OTHER)
        with patch.object(m.time,'monotonic',return_value=10**20):
            self.assertEqual(m.admit(RUN,123),75)
        self.assertTrue(m.release(TOKEN)['released'])
        self.assertEqual(m.admit(RUN,123),0)

    def test_release_stops_future_sender_before_starting_traffic_without_killing_run(self):
        m.admit(RUN,123);self.request();self.command.reset_mock()
        m.release(TOKEN)
        self.assertEqual([c.args for c in self.command.call_args_list],
                         [('systemctl','disable','--now','aiops-m2-sync.timer'),('systemctl','start',m.SERVICE)])
        self.assertEqual(m.read(m.CURRENT)['run_id'],RUN)
        self.assertFalse(m.release(TOKEN)['released'])

    def test_interrupted_release_replays_after_gate_removal(self):
        self.request()
        def fail(*args):
            if args==('systemctl','start',m.SERVICE):raise InterruptedError()
            return ''
        with patch.object(m,'command',side_effect=fail):
            with self.assertRaises(InterruptedError):m.release(TOKEN)
        self.assertTrue(m.RELEASING.exists());self.assertFalse(m.LEASE.exists())
        with self.assertRaises(ValueError):self.request(OTHER)
        self.assertTrue(m.release(TOKEN)['released'])
        self.assertFalse(m.RELEASING.exists())

    def test_incomplete_or_foreign_terminal_never_frees_admission(self):
        m.admit(RUN,123)
        with self.assertRaises(FileNotFoundError):m.complete(RUN,123)
        with self.assertRaises(ValueError):m.complete(RUN,999)
        self.assertTrue(m.CURRENT.exists())

    def test_lease_write_failure_cannot_publish_partial_json(self):
        with patch.object(m.os,'replace',side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):self.request()
        self.assertFalse(m.LEASE.exists());self.assertEqual(m.admit(RUN,123),0)

    def test_symlink_or_existing_uuid_does_not_get_overwritten(self):
        self.state.chmod(0o755)
        with self.assertRaises(ValueError):m.admit(RUN,123)
        self.state.chmod(0o700);m.admit(RUN,123)
        with self.assertRaises(ValueError):m.admit(OTHER,124)
        self.assertEqual(m.read(m.CURRENT)['run_id'],RUN)

    def test_durable_canonical_inventory_legacy_exclusion_and_changed_config(self):
        self.terminal();data=m.inventory_rows();self.assertEqual(len(data[RUN]['files']),2)
        legacy=self.runs/OTHER;legacy.mkdir();(legacy/'run.ndjson').write_text('old evidence')
        data=m.inventory_rows();self.assertFalse(data[OTHER]['canonical_terminal'])
        (self.runs/RUN/'run.started.ndjson').write_text(json.dumps({'run_id':RUN,'config_hash':'a'*64}))
        with self.assertRaises(ValueError):m.inventory_rows()

    def test_unfinished_source_cannot_be_declared_stable(self):
        p=self.runs/RUN;p.mkdir();(p/'run.started.ndjson').write_text('{}')
        with self.assertRaises(ValueError):m.inventory_rows()

    def test_new_inventory_publication_never_overwrites_existing_report(self):
        report=self.root/'inventory.json';m.atomic(report,{'original':True},replace=False)
        before=report.read_bytes()
        with self.assertRaises(FileExistsError):m.atomic(report,{'other':True},replace=False)
        self.assertEqual(report.read_bytes(),before)

    def test_out_of_bounds_or_non_utc_deadline_is_rejected(self):
        for seconds in (-1,10,7201):
            with self.assertRaises(ValueError):m.request(TOKEN,(datetime.now(timezone.utc)+timedelta(seconds=seconds)).isoformat())

    def test_installed_shell_checks_gate_before_directory_and_terminal_before_completion(self):
        shell=Path('lab/k6/run-cycle.sh').read_text()
        self.assertLess(shell.index(' admit --run-id'),shell.index('mkdir -p'))
        self.assertLess(shell.index('trap finish_run EXIT'),shell.index('mkdir -p'))
        self.assertLess(shell.index('"$RUN_DIR/run.finished.ndjson"\n'),shell.index(' complete --run-id'))
        unit=Path('infra/systemd/aiops-traffic.service').read_text()
        self.assertIn('RestartPreventExitStatus=75',unit)


    def test_inventory_requires_idle_producer_and_returns_stable_checksummed_rows(self):
        self.request();self.terminal()
        with patch.object(m,'SCENARIO_LOCK',self.root/'scenario.lock'), \
             patch.object(m.subprocess,'run',return_value=Mock(returncode=3,stdout='inactive\n')):
            report=self.root/'report.json';data=m.inventory(TOKEN,report)
            self.assertEqual(data['runs'][RUN]['files'],m.inventory_rows()[RUN]['files'])
            self.assertEqual(len(data['inventory_sha256']),64)
            with self.assertRaises(ValueError):m.inventory(TOKEN,report)
            with patch.object(m,'inventory_rows',side_effect=[{'first':1},{'second':2}]):
                with self.assertRaises(ValueError):m.inventory(TOKEN,self.root/'changed.json')
        self.assertFalse((self.root/'changed.json').exists())

    def test_active_admission_prevents_stable_inventory_until_terminal_durable(self):
        m.admit(RUN,123);self.request()
        with self.assertRaises(ValueError):m.inventory(TOKEN,self.root/'report.json')
        self.assertFalse((self.root/'report.json').exists())


    def test_pre_upgrade_or_manual_generator_blocks_overlapping_admission(self):
        with patch.object(m,'command',return_value='aiops-k6-continuous'):
            with self.assertRaises(ValueError):m.admit(RUN,123)
        self.assertFalse(m.CURRENT.exists())


    def test_reboot_losing_run_state_does_not_open_durable_lease(self):
        self.request()
        self.boot.write_text('boot-after')
        self.assertEqual(m.admit(RUN,123),75)
        with self.assertRaises(ValueError):m.release(TOKEN)
        self.assertTrue(m.LEASE.exists());self.command.assert_any_call('systemctl','is-active',m.SERVICE)
        self.assertFalse(m.RECONCILED.exists())

    def test_rebooted_open_release_intent_is_closed_until_new_reconciliation(self):
        self.request()
        with patch.object(m,'command',side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):m.release(TOKEN)
        self.boot.write_text('boot-after')
        self.assertEqual(m.admit(RUN,123),75)
        with self.assertRaises(ValueError):m.release(TOKEN)

    def test_dead_preparer_recovery_preserves_files_without_terminal(self):
        m.admit(RUN,123)
        folder=self.runs/RUN;folder.mkdir();(folder/'config.json').write_text('partial preparation')
        before=(folder/'config.json').read_bytes()
        with patch.object(m,'parent_alive',return_value=False):
            receipt=m.recover_preparation(RUN)
        self.assertTrue(receipt['no_terminal_created']);self.assertFalse(m.CURRENT.exists())
        self.assertEqual((folder/'config.json').read_bytes(),before)
        self.assertFalse((folder/'run.finished.ndjson').exists())
        self.assertEqual(m.admit(OTHER,124),0)

    def test_recovery_refuses_live_parent_generator_and_canonical_run(self):
        m.admit(RUN,123)
        with self.assertRaises(ValueError):m.recover_preparation(RUN)
        with patch.object(m,'parent_alive',return_value=False),patch.object(m,'command',return_value='generator'):
            with self.assertRaises(ValueError):m.recover_preparation(RUN)
        self.terminal()
        with patch.object(m,'parent_alive',return_value=False):
            with self.assertRaises(ValueError):m.recover_preparation(RUN)
        self.assertTrue(m.CURRENT.exists())

    def test_own_early_exit_trap_clears_only_matching_preparation(self):
        m.admit(RUN,123)
        with self.assertRaises(ValueError):m.recover_preparation(RUN,999)
        m.recover_preparation(RUN,123)
        self.assertFalse(m.CURRENT.exists());self.assertFalse((self.runs/RUN).exists())

    def test_interrupted_preparation_receipt_is_replayed_without_rewriting_evidence(self):
        m.admit(RUN,123)
        real=Path.unlink
        def interrupted(path,*args,**kwargs):
            if path==m.CURRENT:raise InterruptedError()
            return real(path,*args,**kwargs)
        with patch.object(m,'parent_alive',return_value=False),patch.object(Path,'unlink',interrupted):
            with self.assertRaises(InterruptedError):m.recover_preparation(RUN)
        with patch.object(m,'parent_alive',return_value=False):m.recover_preparation(RUN)
        self.assertFalse(m.CURRENT.exists());self.assertFalse((self.runs/RUN/'run.finished.ndjson').exists())

    def test_exact_transport_audit_flags_and_legacy_classification(self):
        self.terminal()
        audit='88cf4ab0-130c-464b-80b0-e3dc54e69e1e';self.terminal(audit)
        legacy=self.runs/OTHER;legacy.mkdir();(legacy/'run.ndjson').write_text('legacy')
        rows=m.inventory_rows()
        self.assertEqual(rows[RUN]['classification'],'importable')
        self.assertEqual(rows[audit]['classification'],'audit-only')
        self.assertEqual(rows[audit]['transport_path'],'.audit/'+audit)
        self.assertEqual(rows[OTHER]['classification'],'legacy')
        self.assertIsNone(rows[OTHER]['transport_path'])

    @unittest.skipUnless(importlib.util.find_spec('psycopg'),'real M2 consumer runs in Data CI')
    def test_real_consumer_rejects_previously_accepted_incomplete_fixture(self):
        from data.datasets.ground_truth_worker import validate_complete_run
        folder=self.terminal();(folder/'run.finished.ndjson').write_text(json.dumps({'run_id':RUN,'status':'completed','exit_code':0}))
        with patch.object(m,'consumer',side_effect=lambda p:asdict(validate_complete_run(p))):
            with self.assertRaises(ValueError):m.inventory_rows()

    @unittest.skipUnless(importlib.util.find_spec('psycopg'),'real M2 consumer runs in Data CI')
    def test_real_consumer_accepts_valid_active_and_preserves_transport_only_audit(self):
        from data.datasets.ground_truth_worker import validate_complete_run
        self.terminal();self.terminal('88cf4ab0-130c-464b-80b0-e3dc54e69e1e')
        def consume(p):return json.loads(json.dumps(asdict(validate_complete_run(p)),default=str))
        with patch.object(m,'consumer',side_effect=consume):rows=m.inventory_rows()
        self.assertEqual(rows[RUN]['m2_record']['status'],'done')
        self.assertNotIn('m2_record',rows['88cf4ab0-130c-464b-80b0-e3dc54e69e1e'])


    def reboot_receipt(self):
        self.request();self.boot.write_text('boot-after')
        data={'token':TOKEN,'node2_boot':'boot-after','observed_utc':datetime.now(timezone.utc).isoformat(),
              'm2_approval_ref':'M2 exact frozen batch review',
              'approved_source_inventory_sha256':m.inventory_digest(m.inventory_rows()),
              'node0_importer_timer':{'ActiveState':'inactive','UnitFileState':'disabled'},
              'node0_importer_service':'inactive',
              'generation':{'state':'complete','sync_id':OTHER}}
        path=self.root/'m2-receipt.json';m.atomic(path,data);return path,data

    def test_reboot_reconciliation_needs_exact_batch_and_both_shutdown_proofs(self):
        path,data=self.reboot_receipt()
        with patch.object(m,'sender_idle',side_effect=ValueError('sender enabled')):
            with self.assertRaises(ValueError):m.reconcile_reboot(TOKEN,path)
        with patch.object(m,'sender_idle'):
            for patch_data in [{'node0_importer_service':'active'},
                               {'approved_source_inventory_sha256':'f'*64},
                               {'node2_boot':'old'}, {'m2_approval_ref':''}]:
                m.atomic(path,{**data,**patch_data})
                with self.assertRaises(ValueError):m.reconcile_reboot(TOKEN,path)
            m.atomic(path,data);m.reconcile_reboot(TOKEN,path)
            self.assertEqual(m.admit(RUN,123),75)
            self.assertTrue(m.release(TOKEN)['released'])
            self.assertEqual(m.admit(RUN,123),0)

    def test_reboot_inventory_is_review_only_and_does_not_reopen_admission(self):
        self.request();self.boot.write_text('boot-after');self.terminal()
        with patch.object(m,'sender_idle'),patch.object(m,'SCENARIO_LOCK',self.root/'scenario.lock'), \
             patch.object(m.subprocess,'run',return_value=Mock(returncode=3,stdout='inactive\n')):
            with self.assertRaises(ValueError):m.inventory(TOKEN,self.root/'normal.json')
            result=m.inventory(TOKEN,self.root/'reboot.json',reboot_review=True)
        self.assertEqual(result['purpose'],'reboot_review_only')
        self.assertEqual(m.admit(OTHER,123),75)
        with self.assertRaises(ValueError):m.release(TOKEN)

    def test_reboot_from_open_release_intent_still_blocks_before_reconciliation(self):
        self.request()
        def fail(*args):
            if args==('systemctl','start',m.SERVICE):raise InterruptedError()
            return ''
        with patch.object(m,'command',side_effect=fail):
            with self.assertRaises(InterruptedError):m.release(TOKEN)
        self.assertTrue(m.read(m.RELEASING)['admission_open'])
        self.boot.write_text('boot-after')
        self.assertEqual(m.admit(RUN,123),75)
        with self.assertRaises(ValueError):m.release(TOKEN)

    @unittest.skipUnless(importlib.util.find_spec('psycopg'),'real M2 consumer runs in Data CI')
    def test_staged_real_consumer_subprocess_never_connects_to_database(self):
        import shutil,sys
        asset=self.root/'consumer';(asset/'venv/bin').mkdir(parents=True)
        (asset/'venv/bin/python').symlink_to(sys.executable)
        repo=Path(__file__).resolve().parents[2]
        shutil.copytree(repo/'data/datasets',asset/'data/datasets',ignore=shutil.ignore_patterns('__pycache__'))
        folder=self.terminal()
        # Restore the production function hidden by setUp's mock for this test.
        import importlib.util
        spec=importlib.util.spec_from_file_location('actual_maintenance',repo/'lab/k6/maintenance.py')
        actual=importlib.util.module_from_spec(spec);spec.loader.exec_module(actual)
        import subprocess
        def execute(*args):
            self.assertEqual(args[0],str(asset/'venv/bin/python'))
            return subprocess.check_output([sys.executable,*args[1:]],text=True)
        with patch.object(actual,'ASSET',asset),patch.object(actual,'command',side_effect=execute):record=actual.consumer(folder)
        self.assertEqual(record['run_id'],RUN);self.assertEqual(record['status'],'done')
        (folder/'run.finished.ndjson').write_text('{}')
        with patch.object(actual,'ASSET',asset),patch.object(actual,'command',side_effect=execute),self.assertRaises(Exception):actual.consumer(folder)

    def test_actual_shell_preparation_failures_install_cleanup_before_any_terminal(self):
        import subprocess,sys,shlex
        original=Path('lab/k6/run-cycle.sh').read_text()
        for missing_script in (True,False):
            root=self.root/('missing' if missing_script else 'image-failure')
            project=root/'project';(project/'lab/k6').mkdir(parents=True)
            runs=root/'runs';runs.mkdir();binary=root/'bin';binary.mkdir()
            log=root/'calls.jsonl'
            (project/'lab/k6/maintenance.py').write_text(
                'import sys,json\nwith open('+repr(str(log))+',"a") as f:f.write(json.dumps(sys.argv[1:])+"\\n")\n')
            if not missing_script:(project/'lab/k6/continuous.js').write_text('// workload fixture only\n')
            (binary/'mountpoint').write_text('#!/bin/sh\nexit 0\n')
            (binary/'docker').write_text('#!/bin/sh\nif [ "$1" = compose ]; then echo "name: offline-fixture"; exit 0; fi\nexit 23\n')
            for file in binary.iterdir():file.chmod(0o755)
            script=root/'cycle.sh';script.write_text(original.replace('PROJECT=/srv/aiops/project','PROJECT='+shlex.quote(str(project)))
                .replace('/srv/aiops/data/runs/',str(runs)+'/').replace('/usr/bin/python3',shlex.quote(sys.executable)))
            result=subprocess.run(['/bin/bash',str(script)],capture_output=True,text=True,
                                  env={**os.environ,'PATH':str(binary)+':'+os.environ['PATH']},timeout=10)
            self.assertNotEqual(result.returncode,0)
            calls=[json.loads(line) for line in log.read_text().splitlines()]
            self.assertEqual([c[0] for c in calls],['admit','recover-preparation'])
            folders=list(runs.iterdir());self.assertEqual(len(folders),1)
            self.assertFalse((folders[0]/'run.started.ndjson').exists())
            self.assertFalse((folders[0]/'run.finished.ndjson').exists())


    def test_post_reboot_release_replay_allows_already_reconciled_new_admission(self):
        path,data=self.reboot_receipt()
        with patch.object(m,'sender_idle'):m.reconcile_reboot(TOKEN,path)
        def fail(*args):
            if args==('systemctl','start',m.SERVICE):raise InterruptedError()
            return ''
        with patch.object(m,'command',side_effect=fail):
            with self.assertRaises(InterruptedError):m.release(TOKEN)
        self.assertEqual(m.admit(RUN,123),0)
        folder=self.runs/RUN;folder.mkdir();(folder/'run.started.ndjson').write_text('{}')
        self.assertTrue(m.release(TOKEN)['released'])
        self.assertEqual(m.read(m.CURRENT)['run_id'],RUN)

    def test_exact_transport_selection_includes_all_validation_flags(self):
        for key,value in [('profile','validation'),('exclude_from_ml',True),('scenario','container_failure_validation')]:
            folder=self.terminal()
            record=json.loads((folder/'run.started.ndjson').read_text());record[key]=value
            (folder/'run.started.ndjson').write_text(json.dumps(record))
            row=m.inventory_rows()[RUN]
            self.assertEqual(row['classification'],'audit-only')
            self.assertEqual(row['transport_path'],'.audit/'+RUN)
            self.assertNotIn('m2_record',row)


    def test_dead_preparation_recovery_refuses_other_open_file_references(self):
        m.admit(RUN,123)
        folder=self.runs/RUN;folder.mkdir();evidence=folder/'config.json';evidence.write_text('keep')
        proc=self.proc/'999';(proc/'fd').mkdir(parents=True);(proc/'fd/1').symlink_to(evidence)
        with patch.object(m,'parent_alive',return_value=False):
            with self.assertRaises(ValueError):m.recover_preparation(RUN)
        self.assertTrue(m.CURRENT.exists());self.assertEqual(evidence.read_text(),'keep')

    def test_uncertain_process_inspection_fails_closed(self):
        m.admit(RUN,123);proc=self.proc/'999';(proc/'fd').mkdir(parents=True)
        real=Path.iterdir
        def denied(path):
            if path==proc/'fd':raise PermissionError('uncertain process')
            return real(path)
        with patch.object(m,'parent_alive',return_value=False),patch.object(Path,'iterdir',denied):
            with self.assertRaises(PermissionError):m.recover_preparation(RUN)
        self.assertTrue(m.CURRENT.exists())


    def interrupted_intent_reboot_cycle(self, fail_before_open):
        from data.datasets.ground_truth_worker import validate_complete_run
        def consume(path):
            return json.loads(json.dumps(asdict(validate_complete_run(path)),default=str))
        self.terminal();self.request()
        original={p.name:p.read_bytes() for p in (self.runs/RUN).iterdir()}
        if fail_before_open:
            actual=m.atomic
            def interrupt(path,data,*args,**kwargs):
                if path==m.RELEASING and data.get('admission_open'):
                    raise InterruptedError('lease removed before opening admission')
                return actual(path,data,*args,**kwargs)
            with patch.object(m,'atomic',side_effect=interrupt):
                with self.assertRaises(InterruptedError):m.release(TOKEN)
        else:
            def interrupt(*args):
                if args==('systemctl','start',m.SERVICE):raise InterruptedError('start acknowledgement lost')
                return ''
            with patch.object(m,'command',side_effect=interrupt):
                with self.assertRaises(InterruptedError):m.release(TOKEN)
        self.assertFalse(m.LEASE.exists());self.assertTrue(m.RELEASING.exists())
        self.assertEqual(bool(m.read(m.RELEASING).get('admission_open')),not fail_before_open)
        self.boot.write_text('boot-after-interrupted-release')
        self.assertEqual(m.admit(OTHER,124),75)
        with self.assertRaises(ValueError):m.release(TOKEN)
        with patch.object(m,'consumer',side_effect=consume),patch.object(m,'sender_idle'), \
             patch.object(m,'SCENARIO_LOCK',self.root/'scenario.lock'), \
             patch.object(m.subprocess,'run',return_value=Mock(returncode=3,stdout='inactive\n')):
            with self.assertRaises(ValueError):m.inventory(TOKEN,self.root/'ordinary.json')
            with self.assertRaises(ValueError):m.inventory(OTHER,self.root/'foreign.json',reboot_review=True)
            report=m.inventory(TOKEN,self.root/'reboot-review.json',reboot_review=True)
        self.assertEqual(report['purpose'],'reboot_review_only')
        self.assertEqual(report['runs'][RUN]['m2_record']['status'],'done')
        self.assertEqual(report['classifications']['importable'],[RUN])
        self.assertEqual(m.admit(OTHER,124),75)
        proof={'token':TOKEN,'node2_boot':self.boot.read_text(),
               'observed_utc':datetime.now(timezone.utc).isoformat(),
               'm2_approval_ref':'M2 verified the exact interrupted-release inventory',
               'approved_source_inventory_sha256':report['inventory_sha256'],
               'node0_importer_timer':{'ActiveState':'inactive','UnitFileState':'disabled'},
               'node0_importer_service':'inactive','generation':{'state':'complete','sync_id':OTHER}}
        receipt=self.root/'m2-approved-reboot.json';m.atomic(receipt,proof)
        with patch.object(m,'consumer',side_effect=consume),patch.object(m,'sender_idle'):
            m.reconcile_reboot(TOKEN,receipt)
            self.assertEqual(m.admit(OTHER,124),75)
            self.command.reset_mock()
            self.assertTrue(m.release(TOKEN)['released'])
        self.assertEqual([c.args for c in self.command.call_args_list],
                         [('systemctl','disable','--now','aiops-m2-sync.timer'),('systemctl','start',m.SERVICE)])
        self.assertFalse(m.LEASE.exists());self.assertFalse(m.RELEASING.exists())
        self.assertEqual(m.admit(OTHER,124),0)
        self.assertFalse((self.runs/OTHER).exists())
        self.assertEqual(original,{p.name:p.read_bytes() for p in (self.runs/RUN).iterdir()})
        self.assertFalse((self.root/'ordinary.json').exists());self.assertFalse((self.root/'foreign.json').exists())

    @unittest.skipUnless(importlib.util.find_spec('psycopg'),'real M2 consumer runs in Data CI')
    def test_reboot_inventory_reconcile_restart_after_lease_deleted_before_gate_open(self):
        self.interrupted_intent_reboot_cycle(fail_before_open=True)

    @unittest.skipUnless(importlib.util.find_spec('psycopg'),'real M2 consumer runs in Data CI')
    def test_reboot_inventory_reconcile_restart_after_lease_deleted_and_gate_open(self):
        self.interrupted_intent_reboot_cycle(fail_before_open=False)

    def test_same_boot_release_intent_cannot_replace_a_missing_pilot_lease(self):
        self.request()
        def interrupt(*args):
            if args==('systemctl','start',m.SERVICE):raise InterruptedError()
            return ''
        with patch.object(m,'command',side_effect=interrupt):
            with self.assertRaises(InterruptedError):m.release(TOKEN)
        self.assertFalse(m.LEASE.exists())
        with self.assertRaises(ValueError):m.inventory(TOKEN,self.root/'same-boot.json',reboot_review=True)
        self.assertFalse((self.root/'same-boot.json').exists())
