SELECT SUM(CASE WHEN l_returnflag = 'R' AND l_linestatus = 'F' AND l_discount > 0 THEN 1 ELSE 0 END) FROM lineitem WHERE l_returnflag = 'R' AND l_linestatus = 'F' AND l_discount > 0;
