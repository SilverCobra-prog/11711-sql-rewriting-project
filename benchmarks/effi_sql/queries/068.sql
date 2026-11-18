SELECT to_timestamp(sub.avg_s)::date AS avg_date
FROM lineitem l
CROSS JOIN LATERAL (
  WITH secs AS (
    SELECT EXTRACT(EPOCH FROM l.l_shipdate) AS s
    UNION ALL
    SELECT EXTRACT(EPOCH FROM l.l_commitdate) AS s
  )
  SELECT AVG(s) AS avg_s FROM secs
) AS sub;
