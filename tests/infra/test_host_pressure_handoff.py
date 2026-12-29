"""Host fault handoff: frozen source evidence and canonical phase coverage, no SSH."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from infra.ansible.files import healthy_host as shared
from infra.ansible.files import host_pressure_handoff as handoff

UUID = '11111111-1111-4111-8111-111111111111'


class Handoff(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name);self.root=self.base/'source'/UUID;self.root.mkdir(parents=True)
        self.output=self.base/'handoff'/UUID
        self.profile={'contract':{'schema_version':1,'aggregation':{'window_s':60,'expected_samples':4,'minimum_samples':3},
             'prometheus':{'scrape_interval_s':15,'evaluation_interval_s':15},
             'metric_profiles':{'host':{'required_metrics':list(shared.METRICS)}},
             'targets':[{'target_id':target,'hostname':host,'private_ip':ip,'metric_profile':'host'} for target,(host,ip) in shared.HOSTS.items()]},
             'rules':{'groups':[{'name':'aiops-host','interval':'15s','rules':[{'record':'aiops:'+m,'expr':'1'} for m in shared.METRICS]}]}}
        self.start=datetime(2026,12,29,tzinfo=timezone.utc);offset=0;phases=[]
        for phase,seconds in [('baseline',600),('ramp',30),('fault',600),('release',10),('recovery',600)]:
            phases.append({'phase':phase,'start_utc':(self.start+timedelta(seconds=offset)).isoformat(),
                           'end_utc':(self.start+timedelta(seconds=offset+seconds)).isoformat(),'complete':True});offset+=seconds
        for name in ['timeline.ndjson','source-samples.ndjson','conflict-checks.ndjson','outcome.json','host_pressure.py','healthy_host.py']:
            (self.root/name).write_text('{}\n')
        shared.atomic(self.root/'profile.json',self.profile)
        config={'target_id':'s3.host','scenario':'cpu_pressure','profile_sha256':shared.digest(self.root/'profile.json'),
                'worker_sha256':shared.digest(self.root/'host_pressure.py'),'helper_sha256':shared.digest(self.root/'healthy_host.py'),
                'labels_assigned':False,'partitions_assigned':False}
        shared.atomic(self.root/'config.json',config)
        shared.atomic(self.root/'run.started.ndjson',{'run_id':UUID,'target_id':'s3.host','scenario':'cpu_pressure','status':'running',
                       'start_utc':self.start.isoformat(),'config_hash':shared.digest(self.root/'config.json')})
        (self.root/'phases.ndjson').write_text(''.join(json.dumps(p)+'\n' for p in phases))
        self.end=self.start+timedelta(seconds=offset+1)
        self.reseal()
        stamps=list(range(int(self.start.timestamp())+15,int(self.end.timestamp())+1,15))
        self.response={'host_groups':[{'name':'aiops-host','interval':15,'rules':[
            {'name':'aiops:'+m,'query':'1','health':'ok'} for m in shared.METRICS]}],
            'samples':{m:[{'metric':{'__name__':'aiops:'+m,'target_id':'s3.host'},'values':[[t,'1'] for t in stamps]}] for m in shared.METRICS}}

    def reseal(self):
        shared.atomic(self.root/'evidence.json',{'files_sha256':{p.name:shared.digest(p) for p in self.root.iterdir()
                      if p.name not in ['evidence.json','run.finished.ndjson']}})
        shared.atomic(self.root/'run.finished.ndjson',{'run_id':UUID,'end_utc':self.end.isoformat(),
             'duration_s':int((self.end-self.start).total_seconds()),'status':'completed','exit_code':0,
             'config_hash':shared.digest(self.root/'config.json'),'evidence_sha256':shared.digest(self.root/'evidence.json')})

    def test_canonical_phase_handoff_never_changes_source_or_assigns_labels(self):
        before={p.name:(p.read_bytes(),p.stat().st_mtime_ns) for p in self.root.iterdir()}
        with patch.object(handoff,'retrieve',return_value=self.response) as retrieve:
            report=handoff.prepare(self.root,self.output,'node-0')
            self.assertEqual(retrieve.call_args.args[1],'node-0')
        self.assertTrue(report['technical_coverage_pass']);self.assertFalse(report['qualified'])
        self.assertEqual([r['phase'] for r in report['phases']],['baseline','fault','recovery'])
        self.assertFalse(report['labels_assigned']);self.assertFalse(report['partitions_assigned'])
        self.assertEqual(before,{p.name:(p.read_bytes(),p.stat().st_mtime_ns) for p in self.root.iterdir()})
        self.assertTrue((self.output/'SHA256SUMS').exists())

    def test_missing_canonical_signal_is_missing_not_zero(self):
        self.response['samples']['ram_pct']=[]
        with patch.object(handoff,'retrieve',return_value=self.response):
            report=handoff.prepare(self.root,self.output)
        self.assertFalse(report['technical_coverage_pass'])
        self.assertGreater(report['phases'][0]['coverage']['ram_pct']['windows_below3'],0)

    def test_source_tamper_and_existing_output_fail_before_ssh(self):
        (self.root/'source-samples.ndjson').write_text('changed')
        with patch.object(handoff,'retrieve') as ssh, self.assertRaises(ValueError):handoff.prepare(self.root,self.output)
        ssh.assert_not_called()
        self.reseal();self.output.mkdir(parents=True)
        with patch.object(handoff,'retrieve') as ssh, self.assertRaises(FileExistsError):handoff.prepare(self.root,self.output)
        ssh.assert_not_called()

    def test_duplicated_or_outside_phases_are_rejected(self):
        data=[json.loads(l) for l in (self.root/'phases.ndjson').read_text().splitlines()]
        data[2]['phase']='baseline'
        (self.root/'phases.ndjson').write_text(''.join(json.dumps(p)+'\n' for p in data));self.reseal()
        with self.assertRaises(ValueError):handoff.validate(self.root)

    def test_symlinks_and_in_source_output_are_rejected(self):
        with self.assertRaises(ValueError):handoff.prepare(self.root,self.root/UUID)
        (self.root/'config.json').unlink();(self.root/'config.json').symlink_to(self.root/'outcome.json')
        with self.assertRaises(ValueError):handoff.validate(self.root)


if __name__=='__main__':unittest.main()
