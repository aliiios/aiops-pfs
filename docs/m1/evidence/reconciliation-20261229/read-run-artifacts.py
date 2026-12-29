# Read-only remote collector for this fixed cohort; no importer or cleanup.

import pathlib,json,hashlib,datetime,re,os,subprocess
ids=['06ec48de-a81c-4bd5-8464-ffc66880b0ac', '18347870-4627-4202-b27d-618635ca1eca', '3fec9372-16c2-465e-b9f5-a236d222a451', '56ea9e15-7b9e-4974-b1ad-8f011dd63666', '5e0d87db-6449-4334-87d2-8b845cd25474', '641886f2-775b-443c-a339-4492e83cfd79', '6d1fe8c9-8464-472a-a78a-c42a191e430f', '8170b206-38fa-4d5c-8bfb-08cc59e0c499', 'ac2ff84d-6ba4-44ef-a4ae-987a0e9ea3a1', 'bd827279-e257-49c9-ac4b-d2d7c865d1c9', 'ca07ba6c-b62f-4153-85d9-92a8f95c573a', 'd0c946bf-21ff-4507-9c58-cf4a737eeaa4', 'd87586a2-ca09-4e4d-9f2f-5873f96a104a', 'ebdb9b3e-0eed-4be9-b5f3-31f23255f780', 'f0eb2d6e-7544-4ce1-afcd-57f90eae285f', 'f8630529-9c49-45c4-af18-5ba01ae98145', 'fb1d2c4b-6d78-4b01-af2f-9eb537a70e93']
root=pathlib.Path('/srv/aiops/data/runs')
result={'host':'node2','read_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'run_root':str(root),'runs':[]}
for uuid in sorted(ids):
 p=root/uuid;before={};metadata={};stats={}
 for f in sorted(p.iterdir()):
  if not f.is_file() or f.is_symlink():raise RuntimeError('unsafe artifact')
  raw=f.read_bytes();before[f.name]=hashlib.sha256(raw).hexdigest()
  if f.name in ['run.started.ndjson','run.finished.ndjson','config.json']:metadata[f.name]=raw.decode()
 log=(p/'k6-summary.log').read_text()
 tail=log.splitlines()[-90:]
 selected=[re.sub(r'\x1b\[[0-9;]*m','',l).strip() for l in tail if re.match(r'^\s*(http_reqs|http_req_failed|http_req_duration|checks_total|checks_failed|checks_succeeded|dropped_iterations|iterations)\.',l)]
 def integer(name):
  hits=re.findall(r'(?m)^\s*'+re.escape(name)+r'\.+:\s*(\d+)\b',log)
  return int(hits[-1]) if hits else None
 failures=re.findall(r'(?m)^\s*http_req_failed\.+:\s*([0-9.]+)%\s+(\d+)\s+out of\s+(\d+)',log)
 k6={'summary_lines':selected,'http_reqs':integer('http_reqs'),'checks_total':integer('checks_total'),'iterations':integer('iterations'),'dropped_iterations':integer('dropped_iterations'),'http_req_failed_pct':float(failures[-1][0]) if failures else None,'http_req_failed_count':int(failures[-1][1]) if failures else None}
 after={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(p.iterdir()) if f.is_file() and not f.is_symlink()}
 if before!=after:raise RuntimeError('source changed during read')
 result['runs'].append({'run_id':uuid,'artifacts_sha256':before,'source_metadata_utf8':metadata,'k6':k6,'stable_double_read':True})
legacy=root/'ad39e3fc-4a61-4342-9b0b-4b6a662692b5'
result['legacy']={'run_id':legacy.name,'record_utf8':(legacy/'run.ndjson').read_text(),'artifacts':{f.name:{'sha256':hashlib.sha256(f.read_bytes()).hexdigest(),'size':f.stat().st_size,'mtime_utc':datetime.datetime.fromtimestamp(f.stat().st_mtime,datetime.timezone.utc).isoformat()} for f in legacy.iterdir() if f.is_file()},'k6_summary_lines':[l.strip() for l in (legacy/'k6.log').read_text().splitlines()[-80:] if re.match(r'^\s*(http_reqs|http_req_failed|checks_total|checks_failed|dropped_iterations|iterations)\.',l)],'canonical_records_present':[(legacy/f).exists() for f in ['run.started.ndjson','run.finished.ndjson','config.json']]}
referencing=[]
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit():continue
 try:
  if any(str(legacy).encode() in f.resolve().as_posix().encode() for f in (proc/'fd').iterdir()):referencing.append(int(proc.name))
 except (FileNotFoundError,PermissionError,OSError):pass
result['legacy']['open_file_pids']=referencing
result['legacy']['docker_run_references']=[{'id':i['Id'],'running':i['State']['Running']} for cid in subprocess.check_output(['docker','ps','-aq'],text=True).split() for i in json.loads(subprocess.check_output(['docker','inspect',cid],text=True)) if any(str(legacy) in m.get('Source','') for m in i['Mounts'])]
print(json.dumps(result))
