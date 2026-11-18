SELECT li.* FROM lineitem li INNER JOIN orders o1 ON li.l_orderkey = o1.o_orderkey LEFT JOIN orders o2 ON li.l_orderkey = o2.o_custkey WHERE li.l_shipmode = 'AIR' AND o2.o_orderkey IS NULL
