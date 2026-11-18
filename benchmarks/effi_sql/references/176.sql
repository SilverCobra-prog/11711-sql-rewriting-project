WITH order_lineitems AS (
    SELECT o.o_clerk, o.o_orderpriority, l.l_quantity, l.l_extendedprice
    FROM orders o
    INNER JOIN lineitem l ON o.o_orderkey = l.l_orderkey
)
SELECT o_clerk, o_orderpriority, SUM(l_quantity), SUM(l_extendedprice)
FROM order_lineitems
GROUP BY o_clerk, o_orderpriority;
