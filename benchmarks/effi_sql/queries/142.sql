SELECT p.p_name
FROM part p
LEFT JOIN lineitem l ON l.l_partkey = p.p_partkey
GROUP BY p.p_partkey, p.p_name
HAVING COUNT(l.l_orderkey) FILTER (WHERE l.l_suppkey = 1) = 0;
