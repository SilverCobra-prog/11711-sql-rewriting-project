WITH order_aggregates AS (
  SELECT 
    o.o_custkey,
    l.l_suppkey,
    SUM(o.o_totalprice) AS total
  FROM orders o
  JOIN lineitem l ON o.o_orderkey = l.l_orderkey
  GROUP BY o.o_custkey, l.l_suppkey
)
SELECT 
  c.c_name,
  c.c_address,
  s.s_name,
  SUM(oa.total) AS total
FROM order_aggregates oa
INNER JOIN customer c ON oa.o_custkey = c.c_custkey
INNER JOIN supplier s ON oa.l_suppkey = s.s_suppkey
GROUP BY c.c_name, c.c_address, s.s_name;
