SELECT l_partkey, l_suppkey, COUNT(l_quantity) as dCount FROM lineitem WHERE l_partkey != 0 GROUP BY l_partkey, l_suppkey HAVING COUNT(l_suppkey) > 0
