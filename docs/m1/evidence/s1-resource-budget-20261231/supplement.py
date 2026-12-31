"""Read-only supplemental ETL rootfs, aggregate limits and scrape provenance; no SQL."""
import datetime,json,subprocess,urllib.request
from pathlib import Path

def run(*args):return subprocess.check_output(args,text=True,timeout=25).strip()
def get(path):
    with urllib.request.urlopen('http://127.0.0.1:9090/api/v1/'+path,timeout=10) as f:r=json.load(f)
    assert r['status']=='success'
    return r['data']
r={'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'containers':[]}
for cid in run('docker','ps','-q').splitlines():
    c=json.loads(run('docker','inspect',cid))[0];h=c['HostConfig']
    r['containers'].append({'name':c['Name'],'id':c['Id'],'cpu_limit_nanocpus':h['NanoCpus'],'cpu_quota':h['CpuQuota'],'cpu_period':h['CpuPeriod'],'memory_limit_bytes':h['Memory'],'memory_swap_limit_bytes':h['MemorySwap']})
c=json.loads(run('docker','inspect','--size','aiops-m2-s1-etl-1'))[0]
r['etl_storage']={'id':c['Id'],'writable_layer_bytes':c['SizeRw'],'rootfs_bytes':c['SizeRootFs'],'mounts':[{'type':m['Type'],'destination':m['Destination']} for m in c['Mounts']]}
r['cadvisor_targets']=[{'labels':t['labels'],'scrape_interval':t['scrapeInterval'],'last_scrape':t['lastScrape'],'health':t['health']} for t in get('targets')['activeTargets'] if t['labels']['job']=='cadvisor' and t['labels']['hostname']=='node0']
r['tsdb_lowest_timestamp']=get('query?query=prometheus_tsdb_lowest_timestamp_seconds')['result']
r['prometheus_identity']=json.loads(run('docker','inspect','aiops-s1-prometheus-1'))[0]['Id']
r['deployed_compose_metadata']={k:v for k,v in get('status/runtimeinfo').items() if k in ('startTime','reloadConfigSuccess','lastConfigTime','storageRetention')}
print(json.dumps(r,indent=2,sort_keys=True))
