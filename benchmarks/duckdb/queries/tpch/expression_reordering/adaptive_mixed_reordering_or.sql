SELECT COUNT(*) FROM lineitem WHERE l_returnflag = 'R' OR l_orderkey > 5000 OR l_shipdate > DATE '1990-01-01';
