WITH filtered_orders AS (
    SELECT o_orderdate, o_custkey, o_orderkey
    FROM orders o
    WHERE EXISTS (
        SELECT 1 FROM lineitem l
        WHERE l.l_orderkey = o.o_orderkey
        AND EXISTS (
            SELECT 1 FROM partsupp ps
            WHERE ps.ps_partkey = l.l_partkey AND ps.ps_suppkey = l.l_suppkey
        )
    )
)
SELECT fo.o_orderdate AS time, fo.o_custkey AS person, 
       MAX(fo.o_orderkey) AS id1, 
       MAX(l.l_partkey) AS id2, 
       MAX(l.l_suppkey) AS id3, 
       MAX(ps.ps_partkey) AS id4
FROM filtered_orders fo
JOIN lineitem l ON fo.o_orderkey = l.l_orderkey
JOIN partsupp ps ON l.l_partkey = ps.ps_partkey AND l.l_suppkey = ps.ps_suppkey
GROUP BY fo.o_orderdate, fo.o_custkey;
