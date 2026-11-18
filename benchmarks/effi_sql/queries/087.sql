SELECT * FROM lineitem l WHERE (SELECT COUNT(*) FROM orders o WHERE o.o_orderkey = l.l_orderkey AND o.o_orderstatus <> l.l_returnflag) > 0
