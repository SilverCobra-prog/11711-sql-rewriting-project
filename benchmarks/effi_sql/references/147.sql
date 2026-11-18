SELECT l_orderkey FROM lineitem WHERE l_returnflag IN ('R', 'A') GROUP BY l_orderkey HAVING count(*) = 2;
