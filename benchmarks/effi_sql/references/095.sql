SELECT COUNT(1) 
FROM (
    SELECT l_orderkey
    FROM (
        SELECT l_orderkey, l_extendedprice, l_comment
        FROM lineitem 
        GROUP BY l_orderkey, l_extendedprice, l_comment
    ) AS t1
    GROUP BY l_orderkey
    HAVING COUNT(l_orderkey) > 1
) AS t2
