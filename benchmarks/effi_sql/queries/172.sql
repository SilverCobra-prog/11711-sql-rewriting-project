WITH ordered_orders AS (
    SELECT c.c_name, c.c_mktsegment, o.o_orderkey,
           ROW_NUMBER() OVER (PARTITION BY c.c_name ORDER BY o.o_orderkey) as rn
    FROM customer c
    JOIN orders o ON c.c_custkey = o.o_custkey
),
segment_changes AS (
    SELECT o1.c_name, 
           CASE WHEN o1.c_mktsegment <> o2.c_mktsegment THEN 1 END as changed
    FROM ordered_orders o1
    LEFT JOIN ordered_orders o2 ON o1.c_name = o2.c_name AND o1.rn = o2.rn + 1
)
SELECT c_name, COUNT(changed) + 1
FROM segment_changes
GROUP BY c_name
