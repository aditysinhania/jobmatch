-- Read-only checks for the ingestion shrink guard. Changes nothing.
-- PowerShell:
--   Get-Content docs\ingestion-diagnostics.sql | docker compose exec -T db psql -U jobmatch -d jobmatch

-- 1. Active and inactive listings per source.
SELECT source_name, active, count(*) FROM jobs GROUP BY 1, 2 ORDER BY 1, 2;

-- 2. When were active listings last present in a snapshot?
SELECT source_name,
       count(*) FILTER (WHERE last_seen_at >= now() - interval '1 day')  AS seen_24h,
       count(*) FILTER (WHERE last_seen_at <  now() - interval '1 day'
                          AND last_seen_at >= now() - interval '7 days') AS seen_1_to_7d,
       count(*) FILTER (WHERE last_seen_at <  now() - interval '7 days') AS older
FROM jobs WHERE active GROUP BY 1 ORDER BY 1;

-- 3. Recent runs. Repeated 'partial' with "snapshot has N listings against M in a recent verified one"
--    means absences are not being counted for that source.
SELECT source_name, status, started_at, fetched_count, inserted_count, deactivated_count, error_message
FROM ingestion_runs ORDER BY id DESC LIMIT 20;

-- 4. Proposed and applied retirements.
SELECT id, source_name, status, job_count, active_before, created_at FROM reconciliation_batches ORDER BY id DESC LIMIT 10;
