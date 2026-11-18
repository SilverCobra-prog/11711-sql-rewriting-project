WITH ActiveOrderLineitems AS (
    SELECT l.l_returnflag
    FROM lineitem l
    INNER JOIN orders o ON l.l_orderkey = o.o_orderkey
    WHERE o.o_orderstatus = 'F'
)
SELECT l_returnflag, COUNT(*) AS "Count"
FROM ActiveOrderLineitems
GROUP BY l_returnflag;
