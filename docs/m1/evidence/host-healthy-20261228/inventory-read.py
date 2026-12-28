import os,json,hashlib,datetime
from pathlib import Path
from uuid import UUID
host=os.uname().nodename.split('.')[0]
roots=[Path('/srv/aiops/data/runs')]
if host=='node0':
 base=Path('/srv/aiops/m2/ground-truth')
 if base.is_dir():roots += sorted(p for p in base.glob('runs-*') if p.is_dir() and not p.is_symlink())
result={'host':host,'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'roots':[],
        'host_records':[],'nonhealthy_or_unfinished':[],'errors':[]}
for root in roots:
 if not root.is_dir():continue
 count=0
 for p in root.iterdir():
  try:
   if str(UUID(p.name))!=p.name:continue
  except ValueError:continue
  count+=1
  try:
   if p.is_symlink():raise ValueError('symlink run')
   def read(name):
    f=p/name
    if not f.exists():return None
    if f.is_symlink() or f.stat().st_size>2*1024*1024:raise ValueError('unsafe metadata')
    return json.loads(f.read_text())
   a=read('run.started.ndjson');b=read('run.finished.ndjson')
   if not a:raise ValueError('missing start')
   r={'run_id':p.name,'target':a.get('target_id'),'scenario':a.get('scenario'),
      'start_utc':a.get('start_utc'),'end_utc':b.get('end_utc') if b else None,
      'status':b.get('status') if b else 'unfinished','root':str(root),'config_hash':a.get('config_hash')}
   c=p/'config.json'
   if c.is_file() and not c.is_symlink() and c.stat().st_size<=2*1024*1024:
    r['config_sha256']=hashlib.sha256(c.read_bytes()).hexdigest()
    r['config_matches_start']=r['config_hash']==r['config_sha256']
   else:r['config_matches_start']=None
   if r['target'] in ('s1.host','s2.host','s3.host'):result['host_records'].append(r)
   if host=='node2' and (r['scenario'] not in ('healthy_variable','healthy_low_extended') or r['status']!='completed'):
    result['nonhealthy_or_unfinished'].append(r)
  except (OSError,ValueError,KeyError) as e:result['errors'].append({'run_id':p.name,'error':str(e)[:100]})
 result['roots'].append({'path':str(root),'uuid_entries':count})
print(json.dumps(result,sort_keys=True,indent=2))
