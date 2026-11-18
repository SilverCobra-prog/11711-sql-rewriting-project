WITH lineitem_agg AS (
    SELECT l_orderkey, SUM(l_quantity) as total_quantity, SUM(l_extendedprice) as total_price
    FROM lineitem
    GROUP BY l_orderkey
)
SELECT o.o_clerk, o.o_orderpriority, SUM(la.total_quantity), SUM(la.total_price)
FROM orders o
INNER JOIN lineitem_agg la ON o.o_orderkey = la.l_orderkey
GROUP BY o.o_clerk, o.o_orderpriority;
