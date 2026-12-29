-- Reproduce window availability, never approvals, labels or imports.
-- Set runs_json to the compact JSON in sql-inputs.json. reference_id is an
-- application UUID used only as an interval join key for host observations.
BEGIN READ ONLY;
SET LOCAL TIME ZONE 'UTC';
SET LOCAL statement_timeout = '20s';
COPY (
  WITH input AS (
    SELECT * FROM jsonb_to_recordset(:'runs_json'::jsonb)
    AS i(reference_id text, target_id text, start_utc timestamptz,
         end_utc timestamptz, cohort text)
  ), windows AS (
    SELECT i.*, w.window_end, f.quality, f.cpu_pct, f.ram_pct, f.disk_pct,
           f."net_rx_Bps", f."net_tx_Bps", f.net_err_ps, f.uptime_s
    FROM input i
    CROSS JOIN LATERAL generate_series(
      date_trunc('minute', i.start_utc + interval '119.999999 seconds'),
      date_trunc('minute', i.end_utc), interval '60 seconds'
    ) w(window_end)
    LEFT JOIN features f
      ON f.target_id = i.target_id AND f.window_end = w.window_end
  )
  SELECT cohort, target_id AS target, reference_id AS id,
         count(*) AS expected,
         count(*) FILTER (WHERE quality = 'valid') AS valid,
         count(*) FILTER (WHERE quality = 'partial') AS partial,
         count(*) FILTER (WHERE quality = 'missing') AS missing,
         count(*) FILTER (WHERE quality IS NULL) AS absent,
         count(*) FILTER (WHERE quality = 'valid'
           AND cpu_pct IS NOT NULL AND ram_pct IS NOT NULL
           AND disk_pct IS NOT NULL AND "net_rx_Bps" IS NOT NULL
           AND "net_tx_Bps" IS NOT NULL AND net_err_ps IS NOT NULL
           AND uptime_s IS NOT NULL) AS complete_host
  FROM windows GROUP BY cohort, target_id, reference_id
  ORDER BY cohort, target_id, reference_id
) TO STDOUT WITH CSV HEADER;
ROLLBACK;
