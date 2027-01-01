\set ON_ERROR_STOP on
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL TIME ZONE 'UTC';
SET LOCAL statement_timeout='30s';
-- Pin the unordered set from the reviewed registry before emitting any rows.
-- Missing variables, malformed JSON and non-arrays raise a psql/SQL error.
SELECT count(*) = 4 AND count(DISTINCT id) = 4
       AND encode(sha256(convert_to(string_agg(id, ',' ORDER BY id COLLATE "C"), 'UTF8')), 'hex')
           = '6f367339c3614e12514eec4f65ff8f837cb8dcb450b7672c03e8f3a5016db3cf'
       AS registry_ok
FROM jsonb_array_elements_text(:'heldout_ids'::jsonb) AS ids(id)
\gset
\if :registry_ok
\else
DO $$ BEGIN RAISE EXCEPTION 'Invalid reserved run registry'; END $$;
\endif
SELECT json_build_object('captured',transaction_timestamp());
SELECT json_build_object('run',row_to_json(r)) FROM experiment_runs r WHERE target_id='s3.lab-api' AND start_utc<'2026-12-26 20:42Z' AND coalesce(end_utc,'infinity')>'2026-12-20 22:37Z';
SELECT json_build_object('feature',row_to_json(f)) FROM features f WHERE target_id='s3.lab-api' AND window_end BETWEEN '2026-12-20 22:38Z' AND '2026-12-26 20:30Z'
 AND EXISTS(SELECT FROM experiment_runs r WHERE r.run_id IN ('4f3c97d6-f861-4a00-9ee6-b2912643ad76','082a30d6-948d-4ea1-89d4-dde9f11053a3','a0d6a544-42d5-483b-9c2a-f1b857ede793','7268ef11-d70e-4c20-9a6f-e7ed050cea0a','f69d02d7-ffbf-4f04-bbec-d6bacee84a33','0fb24fb8-6f24-43de-a5a6-6829781f3e10','44dc6627-39b4-403d-ab5b-065abadd9c7c','01240bf6-bc1c-4aab-be81-cf3933c007e9','ef8e1229-9ad7-4614-9537-a44a6d29ff0f','a5faa773-731c-459d-8077-ddb5ee4b2394','247bee73-0e3b-407b-846f-6d78b41467b4','1e9f81bc-6f3e-4353-ba17-a73d71fc278e','cdd932ea-ee7a-452b-b455-11ea860c2431','a58cc25d-6698-4344-9249-dd2dfce7f2f3','2c2ccbf5-a12a-4944-9ce7-57ee6e400f6d','e95df34f-6d76-4414-a49a-403bdf6c10f4','dc61e0f2-6580-4340-91b0-d589c629f8c6','853c6608-3182-4185-a1d7-9e1e025a96d8','3a2a3548-7ea8-4631-b570-85550527aa4b') AND r.target_id=f.target_id AND f.window_end-interval '60 seconds'>=r.start_utc AND f.window_end<=r.end_utc)
 AND NOT EXISTS(SELECT FROM experiment_runs h WHERE h.run_id IN (SELECT jsonb_array_elements_text(:'heldout_ids'::jsonb)::uuid) AND h.target_id=f.target_id AND f.window_end>h.start_utc AND f.window_end-interval '60 seconds'<h.end_utc)
 ORDER BY window_end;
ROLLBACK;
