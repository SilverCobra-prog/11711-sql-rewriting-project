SELECT l.l_orderkey, l.l_shipdate FROM lineitem l WHERE EXISTS (SELECT 1 FROM orders o WHERE l.l_orderkey = o.o_orderkey)
