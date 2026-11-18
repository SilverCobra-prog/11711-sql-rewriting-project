SELECT COUNT(*) FROM lineitem WHERE l_returnflag = 'R' AND l_orderkey > 5000 AND l_shipdate > DATE '1990-01-01';
