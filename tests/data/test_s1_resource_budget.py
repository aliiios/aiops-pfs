"""Offline checks of the S1 caps, preserved deployment contract and real audit evidence."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

REPO=Path(__file__).resolve().parents[2]
EVIDENCE=REPO/'docs/m1/evidence/s1-resource-budget-20261231'
spec=importlib.util.spec_from_file_location('resource_verify',EVIDENCE/'verify.py')
v=importlib.util.module_from_spec(spec);spec.loader.exec_module(v)


def seal(root):
    (root/'SHA256SUMS').write_text(''.join(hashlib.sha256(p.read_bytes()).hexdigest()+'  '+p.name+'\n'
        for p in sorted(root.iterdir()) if p.is_file() and p.name!='SHA256SUMS'))


class S1Budget(unittest.TestCase):
    def test_only_confirmed_cpu_and_memory_fields_change(self):
        old=yaml.safe_load((EVIDENCE/'compose-before.yml').read_text())
        new=yaml.safe_load((REPO/'data/compose.s1.yml').read_text())
        budgets=json.loads((EVIDENCE/'budgets.json').read_text())
        for service,limits in budgets['services'].items():
            self.assertEqual(float(new['services'][service].pop('cpus')),limits['cpu_cores'])
            self.assertEqual(new['services'][service].pop('mem_limit'),limits['memory_bytes'])
        # Full structural comparison protects volumes, ports, networks, credentials
        # references, health, images and batch settings against unrelated drift.
        self.assertEqual(new,old)
        self.assertEqual(hashlib.sha256((EVIDENCE/'compose-before.yml').read_bytes()).hexdigest(),budgets['baseline_compose_sha256'])

    @unittest.skipUnless(shutil.which('docker'),'Docker Compose CLI unavailable')
    def test_actual_compose_model_accepts_decimal_byte_caps_and_same_volume(self):
        env={**os.environ,'POSTGRES_PASSWORD':'offline-validation','ETL_DB_PASSWORD':'offline-validation'}
        output=subprocess.check_output(['docker','compose','--env-file','/dev/null','-f',str(REPO/'data/compose.s1.yml'),
            '--profile','etl','config','--format','json'],cwd=REPO,env=env,text=True,timeout=30)
        model=json.loads(output)
        self.assertEqual(int(model['services']['postgres']['mem_limit']),8000000000)
        self.assertEqual(int(model['services']['etl']['mem_limit']),2000000000)
        self.assertEqual(float(model['services']['postgres']['cpus']),3.0)
        self.assertEqual(float(model['services']['etl']['cpus']),1.0)
        self.assertEqual(model['volumes']['postgres_data']['name'],'aiops-m2-s1_postgres_data')
        self.assertEqual(model['services']['postgres']['volumes'][0]['source'],'postgres_data')

    def container(self):
        return {'limits_by_ancestor':[{'cpu.max':'max 100000','cpuset.cpus.effective':'0-3','memory.max':'max','memory.swap.max':'max','pids.max':'154270'}]}

    def test_parent_quotas_are_effective_when_leaf_is_unlimited(self):
        c=self.container()
        c['limits_by_ancestor'].append({'cpu.max':'150000 100000','cpuset.cpus.effective':'0-3',
            'memory.max':'500000000','memory.swap.max':'0','pids.max':'40'})
        result=v.effective_limits(c,32,1000000000,100000000)
        self.assertEqual(result['cpu_quota_cores'],1.5)
        self.assertEqual(result['effective_memory_capacity_bytes'],500000000)
        self.assertEqual(result['effective_swap_capacity_bytes'],0)
        self.assertEqual(result['effective_pids_limit'],40)

    def test_cpuset_restricts_capacity_without_inventing_a_quota(self):
        c=self.container();c['limits_by_ancestor'][0]['cpuset.cpus.effective']='0-1,8'
        result=v.effective_limits(c,32,1000000000,100000000)
        self.assertIsNone(result['cpu_quota_cores'])
        self.assertEqual(result['effective_cpu_capacity_cores'],3)
        self.assertIsNone(result['memory_cgroup_limit_bytes'])
        self.assertEqual(result['effective_memory_capacity_bytes'],1000000000)

    def test_missing_or_invalid_cgroup_evidence_fails(self):
        for change in ({'cpu.max':None},{'cpu.max':'300000 0'},{'memory.max':'-1'},{'cpuset.cpus.effective':''}):
            with self.subTest(change=change):
                c=self.container();c['limits_by_ancestor'][0].update(change)
                with self.assertRaises(ValueError):v.effective_limits(c,32,1000000000,100000000)

    def test_real_evidence_has_no_deployed_cpu_memory_or_verified_storage_quota(self):
        report=v.verify(EVIDENCE)
        self.assertFalse(report['live_limits_applied']);self.assertFalse(report['storage_quotas_verified'])
        for row in report['services'].values():
            self.assertIsNone(row['effective_limits']['cpu_quota_cores'])
            self.assertIsNone(row['effective_limits']['memory_cgroup_limit_bytes'])
            self.assertLess(row['resource_series_sample_fraction'],.95)
            self.assertTrue(row['observed_peak_below_proposed_cpu'])
            self.assertTrue(row['observed_peak_below_proposed_memory'])
        self.assertEqual(report['aggregate']['proposed_total_cpu_caps_cores'],9.5)
        self.assertEqual(report['aggregate']['proposed_total_memory_caps_bytes'],18858370048)

    def copy_evidence(self,root):
        for p in EVIDENCE.iterdir():
            if p.is_file():shutil.copyfile(p,root/p.name)

    def test_tampered_snapshot_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);self.copy_evidence(root)
            with (root/'node0.json').open('a') as stream:stream.write('\n')
            with self.assertRaisesRegex(ValueError,'checksum mismatch'):v.verify(root)

    def test_history_must_match_actual_container_even_with_consistent_manifest(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);self.copy_evidence(root)
            data=json.loads((root/'node0.json').read_text())
            data['prometheus']['aiops-m2-s1-etl-1']['container_cpu_usage_seconds_total']['peak_24h']['result'][0]['metric']['id']='foreign'
            (root/'node0.json').write_text(json.dumps(data));seal(root)
            with self.assertRaisesRegex(ValueError,'history identity mismatch'):v.verify(root)
