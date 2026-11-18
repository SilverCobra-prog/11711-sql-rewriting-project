SELECT o_orderkey FROM orders WHERE o_orderdate > '1995-10-01' INTERSECT SELECT l_orderkey FROM lineitem WHERE l_shipdate < '1996-04-26'
