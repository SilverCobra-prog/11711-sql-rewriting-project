WITH user_date_stats AS MATERIALIZED (
  SELECT c.c_custkey AS user_id,
         EXTRACT(YEAR FROM MAX(o.o_orderdate)) - EXTRACT(YEAR FROM MIN(o.o_orderdate)) + 1 AS max_minus_min,
         COUNT(*) AS total_rows
  FROM customer c
  JOIN orders o ON c.c_custkey = o.o_custkey
  GROUP BY c.c_custkey
)
SELECT user_id, total_rows AS total,
       CASE WHEN total_rows = max_minus_min THEN 'Y' ELSE 'N' END AS sequential
FROM user_date_stats
ORDER BY user_id;
