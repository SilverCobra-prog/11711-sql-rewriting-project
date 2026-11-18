SELECT l_orderkey
FROM (
    SELECT l_orderkey, l_partkey
    FROM lineitem
    WHERE l_shipdate >= '1995-01-01'
    GROUP BY l_orderkey, l_partkey
) AS unique_parts
GROUP BY l_orderkey
HAVING COUNT(l_partkey) > 1
