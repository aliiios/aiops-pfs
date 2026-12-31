import json,datetime,psycopg
from psycopg.rows import dict_row
with psycopg.connect(connect_timeout=5, options='-c default_transaction_read_only=on -c statement_timeout=15000 -c timezone=UTC',row_factory=dict_row) as connection:
 with connection.transaction():
  connection.execute('SET TRANSACTION READ ONLY')
  snap=connection.execute('SELECT current_timestamp as utc, current_setting(\'transaction_read_only\') as read_only').fetchone()
  rows=connection.execute("SELECT target_id,window_end,quality,counts,cpu_pct,ram_pct,latency_ms,err_pct,availability FROM public.features WHERE target_id=%s AND window_end >= %s AND window_end <= %s ORDER BY window_end",('s3.lab-api','2026-12-27T19:15:00Z','2026-12-27T19:31:00Z')).fetchall()
  run=connection.execute('SELECT run_id,target_id,scenario,status,start_utc,end_utc,config_hash FROM public.experiment_runs WHERE run_id=%s',('216aa51b-be5a-4797-afb5-98d41a8a9986',)).fetchone()
  print(json.dumps({'snapshot':snap,'run':run,'rows':rows},default=str))
 connection.rollback()
