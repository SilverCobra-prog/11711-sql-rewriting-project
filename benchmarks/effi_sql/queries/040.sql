SELECT * FROM lineitem t1 WHERE t1.l_shipdate = (SELECT MAX(t2.l_shipdate) FROM lineitem t2 WHERE t2.l_orderkey = t1.l_orderkey);
