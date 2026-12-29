# Read-only remote collector. Example: ssh node0 sudo -n python3 - < this-file

import json,pathlib,subprocess,hashlib,datetime,os,collections,re
START='2026-12-21T12:39:25Z';END='2026-12-27T18:48:22Z'
def run(*a):return subprocess.check_output(a,text=True,timeout=35)
def stamp(us):return datetime.datetime.fromtimestamp(int(us)/1e6,datetime.timezone.utc).isoformat()
def file(p):
 p=pathlib.Path(p)
 if not p.is_file() or p.is_symlink():return {'path':str(p),'present':False}
 st=p.stat();return {'path':str(p),'present':True,'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'mtime_utc':datetime.datetime.fromtimestamp(st.st_mtime,datetime.timezone.utc).isoformat()}
host=os.uname().nodename.split('.')[0]
r={'host':host,'collected_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'history_scope':{'start':START,'end':END},'boot_id':pathlib.Path('/proc/sys/kernel/random/boot_id').read_text().strip(),'boot_time_s':next(l.split()[1] for l in pathlib.Path('/proc/stat').read_text().splitlines() if l.startswith('btime ')),'containers':[],'files':[],'errors':[]}
for name in ['aiops-exporters-node-exporter-1','aiops-exporters-cadvisor-1']:
 i=json.loads(run('docker','inspect',name))[0]
 r['containers'].append({'name':name,'id':i['Id'],'created':i['Created'],'started':i['State']['StartedAt'],'running':i['State']['Running'],'restarts':i['RestartCount'],'image_ref':i['Config']['Image'],'image_id':i['Image'],'mounts':i['Mounts'],'network_mode':i['HostConfig']['NetworkMode'],'command':i['Config']['Cmd']})
for p in ['/srv/aiops/project/infra/compose.exporters.yml','/srv/aiops/project/monitoring/prometheus/rules/host.yml','/srv/aiops/m2/project/contracts/metric.yml','/srv/aiops/project/contracts/metric.yml','/etc/systemd/system/aiops-traffic.service','/srv/aiops/project/lab/k6/run-cycle.sh']:
 r['files'].append(file(p))
r['filesystem']=run('findmnt','-J','-T','/srv/aiops','-o','SOURCE,TARGET,FSTYPE,UUID')
r['interfaces']=[{'ifname':i['ifname'],'address':i.get('address'),'operstate':i.get('operstate'),'ipv4':[a['local'] for a in i.get('addr_info',[]) if a['family']=='inet']} for i in json.loads(run('ip','-j','address')) if i['ifname'] in ['enp6s0f0','enp129s0f0']]
r['journal_boots']=run('journalctl','--list-boots','--utc','--no-pager')
events=[]
raw=run('journalctl','--since',START,'--until',END,'_PID=1','-o','json','--no-pager')
r['systemd_history_records']=len(raw.splitlines())
for line in raw.splitlines():
 d=json.loads(line);unit=d.get('UNIT') or d.get('OBJECT_SYSTEMD_UNIT')
 if isinstance(unit,str) and any(s in unit for s in ['aiops','docker','containerd','network','apt','unattended','ssh']):
  events.append({'utc':stamp(d['__REALTIME_TIMESTAMP']),'unit':unit,'message_id':d.get('MESSAGE_ID'),'job_type':d.get('JOB_TYPE'),'job_result':d.get('JOB_RESULT'),'unit_result':d.get('UNIT_RESULT'),'boot_id':d.get('_BOOT_ID')})
r['service_events']=events
sudo=run('journalctl','--since',START,'--until',END,'_COMM=sudo','-o','json','--no-pager')
activities=[]
for line in sudo.splitlines():
 d=json.loads(line);msg=d.get('MESSAGE','')
 if not isinstance(msg,str) or 'COMMAND=' not in msg:continue
 command=msg.split('COMMAND=',1)[1]
 exe=command.split()[0] if command.split() else ''
 kind='other_command'
 if any(s in command for s in ['systemctl stop','systemctl restart','systemctl start','docker stop','docker kill','docker restart','compose up','compose down','deploy.sh','ansible-playbook']):kind='potential_maintenance'
 elif any(s in command for s in ['python3','/bash','/sh ']):kind='opaque_python_or_shell'
 elif any(s in command for s in ['journalctl','docker inspect','docker ps','docker logs','systemctl status','systemctl show','systemctl list','cat ','stat ','ls ','curl ','findmnt','df ']):kind='recognized_read_command'
 activities.append({'utc':stamp(d['__REALTIME_TIMESTAMP']),'executable':exe,'classification':kind})
r['sudo_activity']=activities;r['sudo_history_records']=len(sudo.splitlines())
r['current_schedules']=[]
for root in ['/etc/cron.d','/var/spool/cron/crontabs']:
 p=pathlib.Path(root)
 if p.is_dir():
  for f in p.iterdir():
   if f.is_file():r['current_schedules'].append({'path':str(f),'mtime_utc':datetime.datetime.fromtimestamp(f.stat().st_mtime,datetime.timezone.utc).isoformat(),'fault_keyword_present':bool(re.search(r'fault|stress|experiment|scenario|tc\s|fio\s',f.read_text(),re.I))})
r['limitations']=['Current configuration fingerprints do not establish a complete historical configuration chain.','Retained journal entries and current schedules cannot rule out deleted logs, unscheduled activity, external faults or direct Docker/process operations.','No host labels, UUIDs, approvals or partitions are generated.']
print(json.dumps(r))
