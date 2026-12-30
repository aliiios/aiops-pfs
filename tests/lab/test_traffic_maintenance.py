"""Offline maintenance leases: no systemd, Docker, SSH or real traffic."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
import threading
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
                          ('CURRENT',self.state/'current.json'),('RELEASING',self.state/'releasing.json'),('RUNS',self.runs)]:
            p=patch.object(m,key,value);p.start();self.addCleanup(p.stop)
        self.command=patch.object(m,'command',side_effect=lambda *a:'enabled' if 'is-enabled' in a else 'active' if 'is-active' in a else '').start()
        self.addCleanup(patch.stopall)
        self.deadline=datetime.now(timezone.utc)+timedelta(seconds=1800)
        patch.object(m,'deadline_from_timer',return_value=self.deadline.timestamp()).start()

    def request(self, token=TOKEN):
        return m.request(token,self.deadline.isoformat())

    def terminal(self, run_id=RUN):
        p=self.runs/run_id;p.mkdir(exist_ok=True)
        (p/'run.started.ndjson').write_text(json.dumps({'run_id':run_id}))
        (p/'run.finished.ndjson').write_text(json.dumps({'run_id':run_id,'status':'completed','exit_code':0}))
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
