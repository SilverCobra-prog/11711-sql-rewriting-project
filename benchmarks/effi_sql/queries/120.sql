SELECT (SELECT STRING_AGG(l.l_partkey::text, ',' ORDER BY l.l_partkey) FROM lineitem AS l WHERE l.l_orderkey = o.o_orderkey) AS project_numbers FROM orders AS o;
