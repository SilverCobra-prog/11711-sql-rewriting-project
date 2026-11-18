SELECT l.l_orderkey FROM lineitem l GROUP BY l.l_orderkey HAVING COUNT(DISTINCT l.l_partkey) = 3;
