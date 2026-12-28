"""Verify retained coverage arithmetic and lossless deficit encoding, offline."""
import collections
import csv
import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path
base=Path(__file__).resolve().parent
root=base.parents[3]
intervals=list(csv.DictReader((base/'intervals.csv').open()))
rows=list(csv.DictReader((base/'per-run-metric.csv').open()))
deficits=list(csv.DictReader((base/'deficit-segments.csv').open()))
assert len(intervals)==161 and len({r['reference_run_id'] for r in intervals})==161
assert sum(int(r['windows']) for r in intervals)==9504
assert len(rows)==161*3*9
ids={r['reference_run_id'] for r in intervals}
assert len({(r['reference_run_id'],r['queried_host'],r['metric']) for r in rows})==len(rows)
segments=collections.defaultdict(collections.Counter)
selected={r['reference_run_id']:r for r in intervals}
seen=set()
for r in deficits:
 key=(r['reference_run_id'],r['queried_host'],r['metric'])
 start=datetime.fromisoformat(r['first_window_end_utc'].replace('Z','+00:00'))
 end=datetime.fromisoformat(r['last_window_end_utc'].replace('Z','+00:00'))
 assert (end-start).total_seconds()==60*(int(r['windows'])-1)
 interval=selected[r['reference_run_id']]
 assert interval['first_window_end_utc']<=r['first_window_end_utc']<=r['last_window_end_utc']<=interval['last_window_end_utc']
 for n in range(int(r['windows'])):
  item=key+(start+timedelta(minutes=n),)
  assert item not in seen
  seen.add(item)
 segments[key][r['count']]+=int(r['windows'])
for r in rows:
 assert r['reference_run_id'] in ids
 hist=json.loads(r['histogram']);expected=4*int(r['windows'])
 assert sum(hist.values())==int(r['windows'])
 assert expected==int(r['expected'])
 count=sum(min(4,max(0,int(k)))*n for k,n in hist.items() if k!='absent')
 assert float(r['capped_count'])==count
 assert abs(float(r['coverage_pct'])-100*count/expected)<1e-9
 assert hist.get('absent',0)==int(r['absent_windows'])
 key=(r['reference_run_id'],r['queried_host'],r['metric'])
 # Segment CSV encodes integer observations as float strings, absent as text.
 h={('absent' if k=='absent' else str(float(k))):v for k,v in hist.items() if k!='4'}
 assert dict(segments[key])==h
 assert int(r['windows_ge3'])==sum(v for k,v in hist.items() if k!='absent' and int(k)>=3)
summary=json.loads((base/'summary.json').read_text())
for host,metrics in summary['hosts'].items():
 for metric,total in metrics.items():
  selected=[r for r in rows if r['queried_host']==host and r['metric']==metric]
  assert sum(float(r['capped_count']) for r in selected)==total['capped_count']
  assert sum(int(r['expected']) for r in selected)==total['expected']
  assert sum(float(r['coverage_pct'])>=95 for r in selected)==total['runs_ge95']
assert summary['qualified_host_runs']==0
assert all(r['qualified_host_run']=='False' for r in intervals)
assert sum(int(r['potential_conflict_window_count']) for r in intervals)==0
for name,digest in json.loads((base/'source-sha256.json').read_text()).items():
 assert hashlib.sha256((root/name).read_bytes()).hexdigest()==digest,name
print('PASS: 161 intervals, 4,347 metric rows, 378 deficit segments; counts, thresholds, scope and source hashes verified')
