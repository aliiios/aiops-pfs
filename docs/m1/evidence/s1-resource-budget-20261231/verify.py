"""Offline arithmetic/integrity verification of the dated read-only S1 evidence."""
import hashlib
import json
import math
from pathlib import Path


def cpuset_count(text):
    cpus=set()
    for group in text.split(','):
        bounds=[int(v) for v in group.split('-')]
        if len(bounds)==1:cpus.add(bounds[0])
        elif len(bounds)==2 and 0<=bounds[0]<=bounds[1]:cpus.update(range(bounds[0],bounds[1]+1))
        else:raise ValueError('invalid cpuset')
    if not cpus or min(cpus)<0:raise ValueError('empty or negative cpuset')
    return len(cpus)


def effective_limits(container, logical_cpus, memory_bytes, swap_bytes):
    levels=container['limits_by_ancestor']
    if not levels or any(levels[0].get(k) in (None,'') for k in ('cpu.max','memory.max','memory.swap.max','cpuset.cpus.effective')):
        raise ValueError('missing leaf cgroup limit evidence')
    quotas=[];memory=[];swap=[];pids=[];cpus=[logical_cpus]
    for level in levels:
        value=level.get('cpu.max')
        if value is not None:
            quota,period=value.split()
            if int(period)<=0:raise ValueError('invalid CPU period')
            if quota!='max':
                if int(quota)<=0:raise ValueError('invalid CPU quota')
                quotas.append(int(quota)/int(period))
        if level.get('cpuset.cpus.effective'):cpus.append(cpuset_count(level['cpuset.cpus.effective']))
        for field,out in [('memory.max',memory),('memory.swap.max',swap),('pids.max',pids)]:
            value=level.get(field)
            if value not in (None,'max'):
                number=int(value)
                if number<0:raise ValueError('negative cgroup limit')
                out.append(number)
    return {'cpu_quota_cores':min(quotas) if quotas else None,
            'effective_cpu_capacity_cores':min(cpus+quotas),
            'memory_cgroup_limit_bytes':min(memory) if memory else None,
            'effective_memory_capacity_bytes':min([memory_bytes]+memory),
            'swap_cgroup_limit_bytes':min(swap) if swap else None,
            'effective_swap_capacity_bytes':min([swap_bytes]+swap),
            'effective_pids_limit':min(pids) if pids else None}


def one_value(query):
    rows=query['result']
    if query['result_type']!='vector' or len(rows)!=1:raise ValueError('missing/ambiguous observation')
    value=float(rows[0]['value'][1])
    if not math.isfinite(value) or value<0:raise ValueError('invalid observed value')
    return value


def verify(root):
    root=Path(root)
    listed={}
    for line in (root/'SHA256SUMS').read_text().splitlines():
        sha,sep,name=line.partition('  ')
        if not sep or Path(name).name!=name or name in listed:raise ValueError('unsafe checksum manifest')
        listed[name]=sha
    files={p.name:p for p in root.iterdir() if p.is_file() and p.name!='SHA256SUMS'}
    if set(listed)!=set(files):raise ValueError('incomplete checksum manifest')
    for name,file in files.items():
        if file.is_symlink() or hashlib.sha256(file.read_bytes()).hexdigest()!=listed[name]:
            raise ValueError('evidence checksum mismatch')
    r=json.loads((root/'node0.json').read_text());extra=json.loads((root/'supplement.json').read_text())
    budget=json.loads((root/'budgets.json').read_text());rows={}
    if not r['identity_unchanged']:raise ValueError('changed live identity')
    for name,container in r['after'].items():
        if any(container[k]!=r['before'][name][k] for k in ('id','image','started_at','restart_count')):raise ValueError('container changed')
        limits=effective_limits(container,r['logical_cpus'],r['host_meminfo_bytes']['MemTotal'],r['host_meminfo_bytes']['SwapTotal'])
        service='etl' if name.endswith('-etl-1') else 'postgres'
        history=r['prometheus'][name]
        cpu=one_value(history['container_cpu_usage_seconds_total']['peak_24h'])
        memory=one_value(history['container_memory_usage_bytes']['peak_24h'])
        count=one_value(history['container_memory_usage_bytes']['raw_sample_count_24h'])
        for metric,observation in history.items():
            for query in observation.values():
                if not isinstance(query,dict) or 'result' not in query:continue
                if any(v['metric'].get('id')!=container['cgroup'] for v in query['result']):raise ValueError('history identity mismatch')
        rows[service]={'effective_limits':limits,'observed_10s':r['observed'][name],
                       'sampled_peak_24h_cpu_cores':cpu,'sampled_peak_24h_memory_bytes':memory,
                       'raw_samples_24h':int(count),'expected_at_15s':5760,
                       'resource_series_sample_fraction':count/5760,
                       'observed_peak_below_proposed_cpu':cpu<budget['services'][service]['cpu_cores'],
                       'observed_peak_below_proposed_memory':memory<budget['services'][service]['memory_bytes']}
    current=extra['containers'];others=[c for c in current if c['name'] not in ('/aiops-m2-s1-postgres-1','/aiops-m2-s1-etl-1')]
    aggregate={'other_cpu_caps_cores':sum(c['cpu_limit_nanocpus']/1e9 for c in others),
               'other_memory_caps_bytes':sum(c['memory_limit_bytes'] for c in others),
               'unbounded_other_containers':[c['name'] for c in others if not c['cpu_limit_nanocpus'] or not c['memory_limit_bytes']]}
    aggregate['proposed_total_cpu_caps_cores']=aggregate['other_cpu_caps_cores']+4
    aggregate['proposed_total_memory_caps_bytes']=aggregate['other_memory_caps_bytes']+10000000000
    assert extra['etl_storage']['id']==r['after']['aiops-m2-s1-etl-1']['id']
    assert extra['cadvisor_targets'][0]['scrape_interval']=='15s'
    assert all(t['health']=='up' for t in r['monitoring_targets']) and len(r['monitoring_targets'])==12
    assert all(v['health']=='ok' and not v['error'] for v in r['rules']) and len(r['rules'])==22
    return {'start_utc':r['start_utc'],'end_utc':r['end_utc'],'services':rows,
            'aggregate':aggregate,'capacity_available_bytes':r['filesystems']['srv_aiops']['available_bytes'],
            'storage_quotas_verified':False,'live_limits_applied':False}


if __name__=='__main__':
    print(json.dumps(verify(Path(__file__).parent),indent=2,sort_keys=True))
