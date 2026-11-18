SELECT sub.o_custkey, sub.roi
FROM (
  SELECT o.o_custkey
  FROM orders o
  JOIN lineitem l ON o.o_orderkey = l.l_orderkey
  GROUP BY o.o_custkey
  ORDER BY COUNT(DISTINCT l.l_partkey) ASC
  LIMIT 5
) AS top_customers
CROSS JOIN LATERAL (
  SELECT
    top_customers.o_custkey,
    SUM(l.l_extendedprice * (1 - l.l_discount)) / SUM(ps.ps_supplycost)::float AS roi
  FROM orders o
  JOIN lineitem l ON o.o_orderkey = l.l_orderkey
  JOIN partsupp ps ON l.l_partkey = ps.ps_partkey AND l.l_suppkey = ps.ps_suppkey
  WHERE o.o_custkey = top_customers.o_custkey
  GROUP BY top_customers.o_custkey
) AS sub
ORDER BY sub.roi DESC;
