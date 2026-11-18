SELECT l_returnflag FROM lineitem WHERE l_shipmode = 'REG AIR' GROUP BY GROUPING SETS ((l_returnflag)) ORDER BY l_returnflag
