SELECT a.user_id, a.total_rows AS total,
       CASE WHEN a.total_rows = b.year_range THEN 'Y' ELSE 'N' END AS sequential
FROM (
  SELECT c.c_custkey AS user_id, COUNT(*) AS total_rows
  FROM customer c
  JOIN orders o ON c.c_custkey = o.o_custkey
  GROUP BY c.c_custkey
) a
JOIN (
  SELECT c.c_custkey AS user_id,
         EXTRACT(YEAR FROM MAX(o.o_orderdate)) - EXTRACT(YEAR FROM MIN(o.o_orderdate)) + 1 AS year_range
  FROM customer c
  JOIN orders o ON c.c_custkey = o.o_custkey
  GROUP BY c.c_custkey
) b ON a.user_id = b.user_id
ORDER BY a.user_id;
