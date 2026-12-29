"""Optional read-only recollection; stdout is a new response, never old evidence."""
import csv
from pathlib import Path
import subprocess
import sys
base=Path(__file__).resolve().parent
candidates=[]
for row in csv.DictReader((base/'intervals.csv').open()):
    candidates.append({'run_id':row['reference_run_id'],'start_utc':row['start_utc'],
                       'end_utc':row['end_utc'],'config_hash':row['reference_config_hash'],
                       'config_evidence':row['reference_config_evidence']})
code='CANDIDATES = '+repr(candidates)+'\n'+(base/'prometheus-read.py').read_text()
subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8',
                '-o','ServerAliveInterval=5','-o','ServerAliveCountMax=2',
                'node0','python3 -'],input=code,text=True,stdout=sys.stdout,check=True,timeout=180)
