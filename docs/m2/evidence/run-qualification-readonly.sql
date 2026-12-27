BEGIN READ ONLY;
SET LOCAL TIME ZONE 'UTC';
SET LOCAL statement_timeout='20s';
COPY (
WITH input AS (
 SELECT * FROM jsonb_to_recordset(:'runs_json'::jsonb)
 AS i(run_id uuid,target_id text,start_utc timestamptz,end_utc timestamptz,phases jsonb)
), segments AS (
 SELECT run_id,target_id,'whole_run' AS segment,start_utc,end_utc FROM input
 UNION ALL
 SELECT i.run_id,i.target_id,p.phase,p.start_utc,p.end_utc FROM input i
 CROSS JOIN LATERAL jsonb_to_recordset(i.phases) p(phase text,start_utc timestamptz,end_utc timestamptz)
), windows AS (
 SELECT s.run_id,s.segment,w.window_end,f.quality,
        EXISTS (
          SELECT 1 FROM experiment_runs other
          WHERE other.target_id=s.target_id AND other.run_id<>s.run_id AND other.status<>'planned'
            AND other.start_utc<w.window_end
            AND COALESCE(other.end_utc,'infinity')>w.window_end-interval '60 seconds'
        ) AS has_overlap
 FROM segments s
 CROSS JOIN LATERAL generate_series(
   date_trunc('minute',s.start_utc+interval '119.999999 seconds'),
   date_trunc('minute',s.end_utc),interval '1 minute'
 ) w(window_end)
 LEFT JOIN features f ON f.target_id=s.target_id AND f.window_end=w.window_end
), counts AS (
 SELECT run_id,segment,count(*) AS expected,count(*) FILTER (WHERE quality='valid') AS valid,
        count(*) FILTER (WHERE quality='partial') AS partial,
        count(*) FILTER (WHERE quality='missing') AS marked_missing,
        count(*) FILTER (WHERE quality IS NULL) AS absent,
        count(*) FILTER (WHERE quality='valid' AND NOT has_overlap) AS valid_nonoverlap,
        count(*) FILTER (WHERE has_overlap) AS overlapping
 FROM windows GROUP BY run_id,segment
)
SELECT i.run_id,(SELECT now()) AS snapshot_utc,
       r.status AS pg_status,r.target_id AS pg_target,r.scenario AS pg_scenario,
       r.start_utc AS pg_start,r.end_utc AS pg_end,r.config_hash AS pg_hash,
       t.metric_profile->>'name' AS profile,s.segment,COALESCE(c.expected,0) AS expected,
       COALESCE(c.valid,0) AS valid,COALESCE(c.partial,0) AS partial,
       COALESCE(c.marked_missing,0) AS marked_missing,COALESCE(c.absent,0) AS absent,
       COALESCE(c.valid_nonoverlap,0) AS valid_nonoverlap,COALESCE(c.overlapping,0) AS overlapping
FROM input i JOIN segments s USING(run_id)
LEFT JOIN experiment_runs r ON r.run_id=i.run_id
LEFT JOIN targets t ON t.target_id=i.target_id
LEFT JOIN counts c ON c.run_id=i.run_id AND c.segment=s.segment
ORDER BY i.run_id,s.segment
) TO STDOUT WITH CSV HEADER;
ROLLBACK;
