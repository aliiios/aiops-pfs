# Stream through SSH with CANDIDATES assigned by the local audit controller.
import json,math,hashlib,datetime,urllib.request,urllib.parse,collections
TARGETS=('s1.host','s2.host','s3.host')
METRICS=('cpu_pct','ram_pct','disk_pct','net_rx_Bps','net_tx_Bps','net_err_ps','uptime_s')
def stamp(x):return datetime.datetime.fromtimestamp(x,datetime.timezone.utc).isoformat().replace('+00:00','Z')
def epoch(s):return datetime.datetime.fromisoformat(s.replace('Z','+00:00')).timestamp()
def get(path):
 with urllib.request.urlopen('http://127.0.0.1:9090/api/v1/'+path,timeout=25) as f:raw=f.read()
 value=json.loads(raw)
 if value['status']!='success':raise ValueError('Prometheus query failed')
 return value['data'],hashlib.sha256(raw).hexdigest()
for c in CANDIDATES:
 c['first_end']=(math.ceil(epoch(c['start_utc'])/60)+1)*60
 c['last_end']=math.floor(epoch(c['end_utc'])/60)*60
start=min(c['first_end'] for c in CANDIDATES);end=max(c['last_end'] for c in CANDIDATES)
report={'collected_utc':stamp(datetime.datetime.now(datetime.timezone.utc).timestamp()),
        'query_start':stamp(start),'query_end':stamp(end),'step_s':60,'queries':[], 'rows':[], 'deficit_segments':[]}
for metric in METRICS+('node_up_observations','node_up_successes'):
 if metric in METRICS:query='count_over_time(aiops:'+metric+'{target_id=~"s[123]\\\\.host"}[60s])'
 else:query=('count' if metric=='node_up_observations' else 'sum')+'_over_time(up{job="node",target_id=~"s[123]\\\\.host"}[60s])'
 data,digest=get('query_range?'+urllib.parse.urlencode({'query':query,'start':start,'end':end,'step':60}))
 if data['resultType']!='matrix':raise ValueError('unexpected response')
 report['queries'].append({'metric':metric,'promql':query,'response_sha256':digest})
 mapping={}
 for series in data['result']:
  target=series['metric'].get('target_id')
  if target not in TARGETS or target in mapping:raise ValueError('unexpected or duplicate target series')
  mapping[target]={int(t):float(v) for t,v in series['values'] if math.isfinite(float(v))}
 for c in CANDIDATES:
  for target in TARGETS:
   values=[mapping.get(target,{}).get(t) for t in range(c['first_end'],c['last_end']+1,60)]
   expected=4*len(values);capped=sum(min(4,max(0,v)) for v in values if v is not None)
   histogram=collections.Counter('absent' if v is None else str(int(v)) for v in values)
   report['rows'].append({'reference_run_id':c['run_id'],'reference_target':'s3.lab-api','queried_host':target,
     'start_utc':c['start_utc'],'end_utc':c['end_utc'],'first_window_end_utc':stamp(c['first_end']),
     'last_window_end_utc':stamp(c['last_end']),'metric':metric,'windows':len(values),'expected':expected,
     'capped_count':capped,'coverage_pct':100*capped/expected if expected else None,
     'windows_ge3':sum(v is not None and v>=3 for v in values),'absent_windows':histogram['absent'],
     'histogram':dict(histogram),'reference_config_hash':c['config_hash'],
     'reference_config_evidence':c['config_evidence'],'host_qualification':'not_qualified_no_host_run'})
   # Lossless RLE of every non-full observation; unlisted windows have count 4.
   active=None
   for i,v in enumerate(values+[4.]):
    t=c['first_end']+i*60
    if v==4:
     if active:report['deficit_segments'].append(active);active=None
    elif active and active['count']==v:active['last_window_end_utc']=stamp(t);active['windows']+=1
    else:
     if active:report['deficit_segments'].append(active)
     active={'reference_run_id':c['run_id'],'queried_host':target,'metric':metric,'count':v,
             'first_window_end_utc':stamp(t),'last_window_end_utc':stamp(t),'windows':1}
rules,_=get('rules')
report['loaded_host_groups']=[g for g in rules['groups'] if g['name']=='aiops-host']
targets,_=get('targets?state=active')
report['live_node_targets']=[{k:t.get(k) for k in ('labels','scrapeUrl','health','lastScrape','lastError')}
 for t in targets['activeTargets'] if t['labels'].get('job')=='node']
print(json.dumps(report,sort_keys=True))
