SELECT DISTINCT l_orderkey
FROM (
    SELECT l_orderkey,
           COUNT(l_partkey) OVER (PARTITION BY l_orderkey) as distinct_parts
    FROM lineitem
    WHERE l_shipdate >= '1995-01-01'
) AS order_parts
WHERE distinct_parts > 1
