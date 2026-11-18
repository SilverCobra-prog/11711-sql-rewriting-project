SELECT 
   n.n_name as country, 
   p.p_type as item_cat, 
   COUNT(*) as cat_sales,
   COUNT(*) OVER () as total_sales,
   COUNT(*)::decimal / COUNT(*) OVER () as share
FROM nation n
JOIN customer c ON c.c_nationkey = n.n_nationkey
JOIN orders o ON o.o_custkey = c.c_custkey
JOIN lineitem l ON l.l_orderkey = o.o_orderkey
JOIN part p ON p.p_partkey = l.l_partkey
JOIN region r ON r.r_regionkey = n.n_regionkey
WHERE r.r_name = 'EUROPE'
GROUP BY n.n_name, p.p_type
