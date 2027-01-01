from data.datasets.dataset_reader import DatasetSnapshot,feature_from_row,run_from_row
from data.datasets.build_dataset import load_approvals,prepare_dataset,summarize
from data.datasets.dataset_splitter import SplitConfig
from data.datasets.development_exporter import export_dataset,sha256_file
from ml.src.dataset_validation import load_verified_development_dataset
from datetime import datetime
from pathlib import Path
import json
dt=datetime.fromisoformat
features=[]; runs=[]
for line in open('snapshot.ndjson'):
    rec=json.loads(line)
    if 'captured' in rec: captured=dt(rec['captured']);continue
    is_run='run' in rec
    row=rec['run'] if is_run else rec['feature']
    for key in (('start_utc','end_utc') if is_run else ('window_end','ingested_at')):
        if row[key]: row[key]=dt(row[key])
    if is_run:runs.append(run_from_row(row))
    else:features.append(feature_from_row(row))
s=DatasetSnapshot(captured,dt('2026-12-20T22:37:00+00:00'),dt('2026-12-26T20:42:00+00:00'),('s3.lab-api',),features,runs)
cat=json.load(open('catalog.json'))
for r in cat['runs']:
    if 'phases' in r:
        # Transition intervals have no binary label in the development contract.
        r['phases']=[p for p in r['phases'] if p['phase'] in ('baseline','fault','recovery')]
p=Path('catalog-builder.json');p.write_text(json.dumps(cat))
a=load_approvals(p,s)
c=SplitConfig(dt('2026-12-21T15:00:00+00:00'),dt('2026-12-26T20:30:00+00:00'),360,300)
new=next(r for r in runs if r.run_id=='4f3c97d6-f861-4a00-9ee6-b2912643ad76')
assert new.target_id=='s3.lab-api' and new.scenario=='healthy_variable' and new.start_utc==dt('2026-12-21T06:38:47Z') and new.end_utc==dt('2026-12-21T07:38:48Z')
res=prepare_dataset(s,a,c)
summary=summarize(s,res,len(a))
print(json.dumps(summary['partitions']),flush=True)
assert not res.partitions['test'] and set(res.run_partitions)==set(a)
assert len(a)==19
root=export_dataset(s,res,Path('output'),'cloudlab-lab-api-development-v1','765a94b5a21eb08ee4197e44790fea92b2102b68')
digest=sha256_file(root/'manifest.json')
v=load_verified_development_dataset(root,digest)
assert sum(map(len,v.partitions.values()))==res.total_rows
import subprocess
subprocess.run(['sha256sum','--check','--status','SHA256SUMS'],cwd=root,check=True)
print(root,digest)
