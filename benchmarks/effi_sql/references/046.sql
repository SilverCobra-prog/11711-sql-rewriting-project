SELECT l.l_orderkey, p.p_name, COUNT(*) AS test_count
FROM lineitem l
JOIN part p ON l.l_partkey = p.p_partkey
GROUP BY l.l_orderkey, p.p_name
ORDER BY l.l_orderkey, p.p_name;
