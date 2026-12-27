BEGIN READ ONLY;
SET LOCAL TIME ZONE 'UTC';
SET LOCAL statement_timeout='15s';
WITH approvals(run_id,config_hash) AS (VALUES
('91918a28-1e4d-486e-bd25-9ef64cdaf124'::uuid,'a99abd9313d4643044d07948b6605e63791f0b9e6efa284033503e8946d316e3'),
('ac175b6f-f463-4588-b8a8-1a4f77fde2a8'::uuid,'a99abd9313d4643044d07948b6605e63791f0b9e6efa284033503e8946d316e3'),
('3f24a63d-5e77-46d2-8517-e51d860ca3da'::uuid,'a99abd9313d4643044d07948b6605e63791f0b9e6efa284033503e8946d316e3')
), windows AS (
SELECT r.run_id, r.target_id, r.start_utc, r.end_utc, r.config_hash=a.config_hash AS hash_matches, f.quality, f.window_end, f.ingested_at,
       w.window_end AS expected_end
FROM approvals a JOIN experiment_runs r USING(run_id)
CROSS JOIN LATERAL generate_series(date_trunc('minute',r.start_utc + interval '119.999999 seconds'),date_trunc('minute',r.end_utc),interval '1 minute') w(window_end)
LEFT JOIN features f ON f.target_id=r.target_id AND f.window_end=w.window_end
WHERE r.status='done'
)
SELECT run_id,target_id,start_utc,end_utc,hash_matches,count(*) AS expected,
       count(*) FILTER (WHERE quality='valid') AS valid,
       count(*) FILTER (WHERE window_end IS NULL) AS absent,
       min(expected_end) FILTER (WHERE window_end IS NULL) AS first_absent,
       max(expected_end) FILTER (WHERE window_end IS NULL) AS last_absent,
       round(percentile_cont(.95) WITHIN GROUP (ORDER BY extract(epoch FROM ingested_at-window_end))::numeric,3) AS p95_persisted_arrival_s
FROM windows GROUP BY 1,2,3,4,5 ORDER BY 3;
ROLLBACK;
