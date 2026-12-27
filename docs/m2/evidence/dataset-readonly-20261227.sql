BEGIN READ ONLY;
SET LOCAL timezone TO 'UTC';
SET LOCAL statement_timeout TO '15s';
SELECT now(), current_setting('transaction_read_only');
SELECT r.target_id,t.kind,r.scenario,r.status,count(*),min(start_utc),max(end_utc)
FROM experiment_runs r JOIN targets t USING(target_id) GROUP BY 1,2,3,4 ORDER BY 1,2,3,4;
SELECT run_id,status,scenario FROM experiment_runs WHERE run_id='88cf4ab0-130c-464b-80b0-e3dc54e69e1e';
SELECT count(*) AS pending_already_in_pg FROM experiment_runs WHERE run_id IN ('0275540d-73ee-41f0-a59b-c77e3e206228','09a1b8bf-1bb1-4706-b83b-2a96d4ad727a','0cc0105c-8a19-4e34-9480-89b24985d7ba','11c7e04b-82a6-4c34-aaa2-05f4078be0d6','11e5b201-cc7d-4238-b175-0256e01a7fa9','1a855701-9e5c-4801-8d0a-7a1b19ff2295','1e530fc0-3bb7-4323-a601-964e9ad3cfdb','2700cd26-a3c4-4b08-821e-f51d113391e1','40556cd0-ba27-454d-8819-a02a58d50f38','4b48f2ad-b56a-4e34-8711-272f8514303b','611b6a0a-bef4-4729-814e-fb01ae370879','769f04f3-5643-47cb-bd24-7e2653122f5e','77ac30bc-07ba-4a7e-a7e6-685aa51b69c6','7dd7ab29-2077-43ac-ad15-f54f31068e93','8235f626-b153-4b05-8508-6a65e8534c59','94d6ab8d-a7bb-44db-bdbf-18da8b3007d5','a5dd35d4-33f7-4c13-924a-8a9b9f067c3c','c049798a-7796-4cbc-a894-a048635de579','c4f51444-b5cb-4145-b9a6-f1fa49e0a188','d76df135-5787-4c87-b551-0cfafcfa8335','eefb1ee8-53ba-4fc0-8ea1-de1309b39897','fee168a4-9b7c-4554-bfda-bfe65f34e2af');
WITH bounds AS (
  SELECT run_id,target_id,start_utc,end_utc
  FROM experiment_runs WHERE run_id IN (
    '3f24a63d-5e77-46d2-8517-e51d860ca3da',
    '91918a28-1e4d-486e-bd25-9ef64cdaf124',
    'ac175b6f-f463-4588-b8a8-1a4f77fde2a8'
  )
)
SELECT b.run_id,b.target_id,b.start_utc,b.end_utc,
       count(*) AS expected, count(*) FILTER (WHERE quality='valid') AS valid,
       count(*) FILTER (WHERE quality='partial') AS partial,
       count(*) FILTER (WHERE quality='missing') AS marked_missing,
       count(*) FILTER (WHERE f.window_end IS NULL) AS absent,
       round(percentile_cont(.95) WITHIN GROUP(ORDER BY extract(epoch FROM f.ingested_at - f.window_end))::numeric,2) AS persisted_delay_p95_s
FROM bounds b
CROSS JOIN LATERAL generate_series(date_trunc('minute',b.start_utc + interval '119.999999 seconds'),date_trunc('minute',b.end_utc),interval '1 minute') w(window_end)
LEFT JOIN features f ON f.target_id=b.target_id AND f.window_end=w.window_end
GROUP BY 1,2,3,4 ORDER BY 3;
ROLLBACK;
