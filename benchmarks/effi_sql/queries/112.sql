SELECT t2.o_custkey, t2.roi
FROM (
  SELECT o.o_custkey
  FROM orders o
  JOIN lineitem l ON o.o_orderkey = l.l_orderkey
  GROUP BY o.o_custkey
  ORDER BY COUNT(DISTINCT l.l_partkey) ASC
  LIMIT 5
) AS t1
JOIN (
  SELECT
    o.o_custkey,
    SUM(l.l_extendedprice * (1 - l.l_discount)) / SUM(ps.ps_supplycost)::float AS roi
  FROM orders o
  JOIN lineitem l ON o.o_orderkey = l.l_orderkey
  JOIN partsupp ps ON l.l_partkey = ps.ps_partkey AND l.l_suppkey = ps.ps_suppkey
  GROUP BY o.o_custkey
) AS t2 ON t1.o_custkey = t2.o_custkey
ORDER BY t2.roi DESC;
