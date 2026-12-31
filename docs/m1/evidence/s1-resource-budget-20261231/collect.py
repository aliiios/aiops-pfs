"""Bounded node0 read-only audit. Stream over existing SSH; never reads env/secrets or SQL."""
import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import socket
import subprocess
import time
import urllib.parse
import urllib.request

NAMES = ('aiops-m2-s1-postgres-1', 'aiops-m2-s1-etl-1')

def utc():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()

def command(*args, timeout=15):
    return subprocess.check_output(args, text=True, timeout=timeout).strip()

def fs(path):
    values = os.statvfs(path)
    mount = json.loads(command('findmnt', '-J', '-T', str(path), '-o', 'TARGET,SOURCE,FSTYPE,OPTIONS'))
    return {'path': str(path), 'mount': mount['filesystems'][0],
            'total_bytes': values.f_blocks*values.f_frsize,
            'available_bytes': values.f_bavail*values.f_frsize,
            'used_bytes': (values.f_blocks-values.f_bfree)*values.f_frsize,
            'available_inodes': values.f_favail}

def snapshot(name):
    info = json.loads(command('docker', 'inspect', name))[0]
    assert info['State']['Running']
    path = next(line[3:] for line in Path('/proc/'+str(info['State']['Pid'])+'/cgroup').read_text().splitlines() if line.startswith('0::'))
    root = Path('/sys/fs/cgroup'); group = root/path.lstrip('/')
    assert group.resolve().is_relative_to(root) and group != root
    levels = []
    for parent in (group, *group.parents):
        if not parent.is_relative_to(root): break
        row = {'path': str(parent.relative_to(root))}
        for member in ('cpu.max','cpuset.cpus.effective','memory.max','memory.swap.max','pids.max'):
            file = parent/member
            row[member] = file.read_text().strip() if file.exists() else None
        levels.append(row)
    counters = {}
    for member in ('cpu.stat','memory.current','memory.peak','memory.stat','memory.events','memory.swap.current','pids.current'):
        file = group/member
        counters[member] = file.read_text().strip() if file.exists() else None
    settings = ('NanoCpus','CpuQuota','CpuPeriod','CpusetCpus','Memory','MemoryReservation','MemorySwap','PidsLimit','StorageOpt')
    mounts = [{k:m[k] for k in ('Type','Name','Source','Destination','RW') if k in m} for m in info['Mounts'] if m['Destination']=='/var/lib/postgresql/data']
    return {'name':name, 'id':info['Id'], 'image':info['Image'], 'started_at':info['State']['StartedAt'],
            'restart_count':info['RestartCount'], 'oom_killed':info['State']['OOMKilled'],
            'health':info['State'].get('Health',{}).get('Status'),
            'docker_limits':{k:info['HostConfig'].get(k) for k in settings},
            'compose_files':info['Config']['Labels'].get('com.docker.compose.project.config_files'),
            'mounts':mounts,'cgroup':path,'limits_by_ancestor':levels,'counters':counters,
            'sample_monotonic':time.monotonic()}

def prom(path):
    with urllib.request.urlopen('http://127.0.0.1:9090/api/v1/'+path,timeout=20) as stream:
        value=json.load(stream)
    if value['status']!='success': raise ValueError('Prometheus error')
    return value['data']

def query(expression, stamp):
    data=prom('query?'+urllib.parse.urlencode({'query':expression,'time':stamp}))
    return {'query':expression,'eval_time':stamp,'result_type':data['resultType'],'result':data['result']}

def main():
    if os.geteuid()!=0 or socket.gethostname().split('.')[0]!='node0':
        raise ValueError('root read-only audit on node0 only')
    result={'start_utc':utc(),'host':'node0','logical_cpus':os.cpu_count()}
    result['host_meminfo_bytes']={line.split(':')[0]:int(line.split()[1])*1024 for line in Path('/proc/meminfo').read_text().splitlines() if line.split(':')[0] in ('MemTotal','MemAvailable','SwapTotal','SwapFree')}
    result['before']={name:snapshot(name) for name in NAMES}
    start=time.monotonic();time.sleep(10)
    result['after']={name:snapshot(name) for name in NAMES}
    result['observed']={}
    for name in NAMES:
        before,after=result['before'][name],result['after'][name]
        assert all(before[k]==after[k] for k in ('id','image','started_at','restart_count'))
        cpu=lambda r:dict(line.split() for line in r['counters']['cpu.stat'].splitlines())
        delta=int(cpu(after)['usage_usec'])-int(cpu(before)['usage_usec'])
        elapsed=after['sample_monotonic']-before['sample_monotonic']
        assert delta>=0 and elapsed>0
        memory=int(after['counters']['memory.current'])
        memory_stat=dict(line.split() for line in after['counters']['memory.stat'].splitlines())
        result['observed'][name]={'interval_s':elapsed,'cpu_cores':delta/elapsed/1e6,
            'memory_current_bytes':memory,'working_set_bytes':memory-int(memory_stat.get('inactive_file',0)),
            'pids_current':int(after['counters']['pids.current'])}
    info=json.loads(command('docker','info','--format','{{json .}}'))
    result['docker']={k:info.get(k) for k in ('DockerRootDir','Driver','CgroupVersion','NCPU','MemTotal','DriverStatus')}
    result['filesystems']={'srv_aiops':fs('/srv/aiops'),'docker_root':fs(info['DockerRootDir'])}
    pg=result['after'][NAMES[0]]['mounts'];assert len(pg)==1 and pg[0]['Type']=='volume'
    result['filesystems']['postgres_volume']=fs(pg[0]['Source'])
    result['active_observations_or_faults']=[line.split()[:4] for line in command('systemctl','list-units','--state=active','--plain','--no-legend','--no-pager').splitlines() if re.search(r'aiops-(?:healthy-host|.*experiment)',line.split()[0])]
    result['allocated_bytes']={}
    if result['active_observations_or_faults']:
        result['allocated_bytes']['gap']='Skipped filesystem walks during an active observation/fault'
    else:
        for key,path in [('postgres_data',pg[0]['Source']),('m2_backups','/srv/aiops/m2/backups')]:
            if Path(path).is_dir():
                try: result['allocated_bytes'][key]=int(command('ionice','-c','3','nice','-n','19','du','-sx','-B1',path,timeout=15).split()[0])
                except subprocess.SubprocessError:result['allocated_bytes'][key]=None
    result['prometheus']={};stamp=time.time()
    for name in NAMES:
        item={}
        for metric in ('container_cpu_usage_seconds_total','container_memory_working_set_bytes','container_memory_usage_bytes'):
            selector=metric+'{job="cadvisor",hostname="node0",name='+json.dumps(name)+'}'
            current=query(selector,stamp);item[metric]={'current':current}
            rows=current['result']
            selected=[r for r in rows if r['metric'].get('id')==result['after'][name]['cgroup']]
            if metric=='container_cpu_usage_seconds_total':
                totals=[r for r in selected if r['metric'].get('cpu')=='total']
                if totals:selected=totals
            if len(selected)!=1:
                item[metric]['gap']='Missing or ambiguous current-container series';continue
            labels={k:v for k,v in selected[0]['metric'].items() if k!='__name__'}
            exact=metric+'{'+','.join(k+'='+json.dumps(v) for k,v in sorted(labels.items()))+'}'
            peak='max_over_time((rate('+exact+'[1m]))[24h:1m])' if metric.startswith('container_cpu') else 'max_over_time('+exact+'[24h])'
            item[metric]['peak_24h']=query(peak,stamp)
            item[metric]['raw_sample_count_24h']=query('count_over_time('+exact+'[24h])',stamp)
        result['prometheus'][name]=item
    for expression in ('aiops_etl_cycle_duration_last_seconds','aiops_etl_ingestion_lag_seconds','aiops_etl_last_successful_cycle_timestamp_seconds','aiops_etl_postgresql_up'):
        result['prometheus'][expression]=query(expression,stamp)
    result['monitoring_targets']=[{'job':t['labels'].get('job'),'target_id':t['labels'].get('target_id'),'health':t['health']} for t in prom('targets')['activeTargets']]
    result['rules']=[{'name':r['name'],'health':r['health'],'error':r.get('lastError','')} for g in prom('rules')['groups'] for r in g['rules']]
    deployed=Path('/srv/aiops/m2/project/data/compose.s1.yml')
    result['deployed_compose_sha256']=hashlib.sha256(deployed.read_bytes()).hexdigest() if deployed.is_file() else None
    final={n:snapshot(n) for n in NAMES}
    result['identity_unchanged']=all(all(final[n][k]==result['before'][n][k] for k in ('id','image','started_at','restart_count')) for n in NAMES)
    result['end_utc']=utc()
    print(json.dumps(result,indent=2,sort_keys=True))

if __name__=='__main__':main()
