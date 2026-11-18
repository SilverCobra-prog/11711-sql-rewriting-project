SELECT
  c.c_mktsegment,
  (SUM(l.l_extendedprice) / 60) AS total_minutes,
  COUNT(DISTINCT c.c_custkey) AS total_users,
  (SUM(l.l_extendedprice) / 60 / NULLIF(COUNT(DISTINCT c.c_custkey), 0)) AS minutes_per_user
FROM
  customer c
  JOIN orders o ON c.c_custkey = o.o_custkey
  JOIN lineitem l ON o.o_orderkey = l.l_orderkey
GROUP BY
  c.c_mktsegment;
