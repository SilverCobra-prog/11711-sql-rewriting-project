SELECT l.l_orderkey, l.l_returnflag, l.l_linestatus FROM lineitem l WHERE NOT (l.l_returnflag = 'A' AND l.l_linestatus = 'B') AND NOT (l.l_returnflag = 'B' AND l.l_linestatus = 'C');
