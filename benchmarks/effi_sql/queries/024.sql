SELECT * FROM lineitem l WHERE (SELECT COUNT(*) FROM lineitem l2 WHERE l2.l_orderkey = l.l_orderkey AND l2.l_returnflag = 'R') = 0;
