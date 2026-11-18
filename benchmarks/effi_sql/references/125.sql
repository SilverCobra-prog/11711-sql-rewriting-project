SELECT o.o_orderdate FROM orders o JOIN customer c ON o.o_custkey = c.c_custkey WHERE c.c_mktsegment = 'AUTOMOBILE' ORDER BY o.o_orderdate DESC LIMIT 1
