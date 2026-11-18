SELECT t.l_orderkey, t.l_partkey, t.l_quantity
FROM (
   SELECT l_orderkey AS l_orderkey, l_partkey AS l_partkey, l_quantity AS l_quantity,
   ROW_NUMBER() OVER (PARTITION BY l_orderkey ORDER BY l_quantity DESC) AS xcol
   FROM lineitem
) t WHERE t.xcol = 1
