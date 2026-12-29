"""Explicit local handoff preparation; no labels, partitions, DB or server writes."""
import argparse
import json
import math
from pathlib import Path
from uuid import UUID
import re
import subprocess
from datetime import datetime

from data.datasets.run_importer import parse_run_directory
from infra.ansible.files.healthy_host import METRICS, HOSTS, atomic, atomic_text, digest, read_profile

FILES={'config.json','profile.json','run.started.ndjson','source-samples.ndjson','conflict-checks.ndjson'}


def epoch(text):
    return datetime.fromisoformat(text.replace('Z','+00:00')).timestamp()


def normalize(query):
    return re.sub(r'\{([^}]+)\}',lambda m:'{'+','.join(sorted(m[1].split(',')))+'}',re.sub(r'\s','',query))


def validate_bundle(root):
    if root.is_symlink() or not root.is_dir():raise ValueError('unsafe bundle directory')
    for name in FILES|{'run.finished.ndjson','evidence.json'}:
        path=root/name
        if path.is_symlink() or not path.is_file() or path.stat().st_nlink!=1 or path.stat().st_size>64*1024**2:
            raise ValueError('unsafe or oversized evidence file')
    run=parse_run_directory(root)
    if run.target_id not in HOSTS or run.end_utc is None:raise ValueError('not a finished host run')
    if run.scenario!='healthy_variable':raise ValueError('unexpected collector scenario')
    finish=json.loads((root/'run.finished.ndjson').read_text())
    evidence=json.loads((root/'evidence.json').read_text())
    if digest(root/'evidence.json')!=finish['evidence_sha256']:raise ValueError('evidence manifest mismatch')
    if set(evidence['files_sha256'])!=FILES:raise ValueError('unexpected evidence files')
    for name,sha in evidence['files_sha256'].items():
        path=root/name
        if path.is_symlink() or digest(path)!=sha:raise ValueError('source evidence changed')
    config=json.loads((root/'config.json').read_text())
    if digest(root/'config.json')!=run.config_hash or config['target_id']!=run.target_id:
        raise ValueError('configuration identity mismatch')
    if config['partitions_assigned'] or config['labels_assigned']:raise ValueError('unexpected dataset assignments')
    if digest(root/'profile.json')!=config['profile_sha256']:raise ValueError('profile mismatch')
    return run,read_profile(root/'profile.json',config['profile_sha256'])


REMOTE = r'''
import json,urllib.request,urllib.parse,math,datetime,socket
if socket.gethostname().split('.')[0]!='node0':raise ValueError('trusted S1 destination is not node0')
base='http://127.0.0.1:9090/api/v1/'
def get(path):
 with urllib.request.urlopen(base+path,timeout=15) as f:r=json.load(f)
 if r['status']!='success':raise ValueError('Prometheus request failed')
 return r['data']
result={'collected_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'queries':{},'samples':{}}
for name in metrics:
 query='aiops:'+name+'{target_id="'+target+'"}['+str(span)+'s]'
 data=get('query?'+urllib.parse.urlencode({'query':query,'time':end}))
 if data['resultType']!='matrix' or len(data['result'])>1:raise ValueError('ambiguous canonical series')
 result['queries'][name]=query
 result['samples'][name]=data['result']
result['host_groups']=[g for g in get('rules')['groups'] if g['name']=='aiops-host']
print(json.dumps(result))
'''


def reserve_destination(root):
    if not root.is_absolute() or str(UUID(root.name))!=root.name:
        raise ValueError('absolute canonical UUID destination required')
    if root.parent.is_symlink():raise ValueError('unsafe handoff parent')
    root.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    root.mkdir(mode=0o700)  # Exclusive reservation: files/dirs/symlinks all fail.


def retrieve(run, s1_ssh_destination='node0'):
    if not re.fullmatch(r'(?:[A-Za-z0-9_][A-Za-z0-9_.-]*@)?[A-Za-z0-9_][A-Za-z0-9_.-]*',s1_ssh_destination):
        raise ValueError('trusted SSH alias or user@hostname required')
    end=run.end_utc.timestamp();span=math.ceil(end-run.start_utc.timestamp())+1
    if not 1<=span<=22000:raise ValueError('query duration out of bounds')
    prefix='metrics='+repr(METRICS)+'\ntarget='+repr(run.target_id)+'\nend='+repr(end)+'\nspan='+repr(span)+'\n'
    response=subprocess.check_output(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8',
        '-o','ServerAliveInterval=5','-o','ServerAliveCountMax=2',
        '-o','StrictHostKeyChecking=yes','-o','UpdateHostKeys=no',s1_ssh_destination,'python3 -'],
        input=prefix+REMOTE,text=True,timeout=150)
    return json.loads(response)


def assess(run,profile,response):
    first=(math.ceil(run.start_utc.timestamp()/60)+1)*60
    last=math.floor(run.end_utc.timestamp()/60)*60
    ends=list(range(first,last+1,60))
    if not ends:raise ValueError('no full UTC windows')
    rules={r['record']:r['expr'] for r in profile['rules']['groups'][0]['rules']}
    groups=response['host_groups'];loaded=groups[0]['rules'] if len(groups)==1 else []
    producer_ok=(len(groups)==1 and groups[0].get('interval')==15 and len(loaded)==len(METRICS) and {r['name'] for r in loaded}=={'aiops:'+m for m in METRICS}
                 and all(r['health']=='ok' and not r.get('lastError')
                         and normalize(r['query'])==normalize(rules[r['name']]) for r in loaded))
    coverage={}
    for name in METRICS:
        series=response['samples'][name]
        if len(series)>1:raise ValueError('duplicate target')
        if series:
            labels=series[0]['metric']
            if labels.get('target_id')!=run.target_id or labels.get('__name__')!='aiops:'+name:
                raise ValueError('wrong canonical series')
        values=series[0]['values'] if series else []
        if len({float(t) for t,v in values})!=len(values):raise ValueError('duplicate sample timestamp')
        counts=[sum(t-60<float(s)<=t and math.isfinite(float(v)) for s,v in values) for t in ends]
        usable=sum(min(4,n) for n in counts);expected=4*len(ends)
        coverage[name]={'usable_capped_samples':usable,'expected':expected,'coverage_pct':100*usable/expected,
                        'windows_below3':sum(n<3 for n in counts),'window_counts':counts}
    return {'run_id':run.run_id,'target_id':run.target_id,'windows':len(ends),'first_window_end':first,
            'last_window_end':last,'producer_matches_snapshot':producer_ok,'coverage':coverage,
            'technical_coverage_pass':run.status=='done' and producer_ok and all(
                c['coverage_pct']>=95 and c['windows_below3']==0 for c in coverage.values()),
            'qualified':False,'approval':'pending M2/M3 including conflict evidence and SQL window quality',
            'partitions_assigned':False,'labels_assigned':False}


def prepare(root, s1_ssh_destination='node0'):
    if any((root/name).exists() for name in ('canonical-samples.json','handoff.json','SHA256SUMS')):
        raise ValueError('preserve existing or partial handoff; use a fresh source-only copy')
    run,profile=validate_bundle(root)
    response=retrieve(run,s1_ssh_destination)
    report=assess(run,profile,response)
    checks=[json.loads(line) for line in (root/'conflict-checks.ndjson').read_text().splitlines()]
    stamps=[epoch(c['utc']) for c in checks]
    report['conflict_checks_clear']=(len(checks)>=2 and not any(c['findings'] for c in checks)
        and 0<=stamps[0]-run.start_utc.timestamp()<=60
        and 0<=run.end_utc.timestamp()-stamps[-1]<=60
        and all(0<=b-a<=60 for a,b in zip(stamps,stamps[1:])))
    report['technical_handoff_pass']=report['technical_coverage_pass'] and report['conflict_checks_clear']
    atomic(root/'canonical-samples.json',response)
    atomic(root/'handoff.json',report)
    names=sorted(FILES|{'evidence.json','run.finished.ndjson','canonical-samples.json','handoff.json'})
    atomic_text(root/'SHA256SUMS',''.join(digest(root/name)+'  '+name+'\n' for name in names))
    return report


def main():
    parser=argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument('--run-dir',type=Path,required=True)
    parser.add_argument('--s1-ssh-destination',default='node0')
    parser.add_argument('--reserve-only',action='store_true')
    args=parser.parse_args()
    if args.reserve_only:
        reserve_destination(args.run_dir)
        print(str(args.run_dir))
        return
    print(json.dumps(prepare(args.run_dir,args.s1_ssh_destination),indent=2))


if __name__=='__main__':main()
