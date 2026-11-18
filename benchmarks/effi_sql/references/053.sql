SELECT DISTINCT ON (l_orderkey) l_orderkey, l_partkey, l_quantity
FROM lineitem
ORDER BY l_orderkey, l_quantity DESC
