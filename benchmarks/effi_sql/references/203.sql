WITH order_lineitems AS (
    SELECT o.o_custkey, o.o_clerk, l.l_quantity
    FROM orders o
    INNER JOIN lineitem l ON o.o_orderkey = l.l_orderkey
)
SELECT o_clerk AS gamertag, COUNT(l_quantity) AS "Trophies", c.c_name AS person
FROM customer c
INNER JOIN order_lineitems ol ON c.c_custkey = ol.o_custkey
GROUP BY o_clerk, c.c_name
ORDER BY COUNT(l_quantity) DESC;
