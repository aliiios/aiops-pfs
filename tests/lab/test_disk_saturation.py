"""Offline bounded writes and orchestration safety, without production access."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from lab.scenarios import disk_saturation as d


class DiskTests(unittest.TestCase):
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
            (run/'run.started.ndjson').write_text(json.dumps({'config_hash':'known'}))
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
