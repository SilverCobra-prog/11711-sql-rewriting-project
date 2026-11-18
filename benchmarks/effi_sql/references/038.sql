SELECT l1.l_orderkey FROM lineitem l1 LEFT JOIN lineitem l2 ON l1.l_orderkey = l2.l_orderkey AND l2.l_returnflag = 'N' WHERE l1.l_returnflag = 'R' AND l2.l_orderkey IS NULL GROUP BY l1.l_orderkey
