SELECT l.l_returnflag, COUNT(*) AS "Count"
FROM lineitem l,
     LATERAL (SELECT 1 FROM orders o WHERE o.o_orderkey = l.l_orderkey AND o.o_orderstatus = 'F' LIMIT 1) s
GROUP BY l.l_returnflag;
