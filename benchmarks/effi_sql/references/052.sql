SELECT c.c_name, o.o_totalprice
FROM orders o
JOIN customer c ON o.o_custkey = c.c_custkey
JOIN (
    SELECT MAX(o2.o_totalprice) AS max_price
    FROM orders o2
    WHERE o2.o_orderpriority = '1-URGENT' AND o2.o_orderstatus IN ('F', 'P')
) mx ON o.o_totalprice = mx.max_price
WHERE o.o_orderpriority = '1-URGENT' AND o.o_orderstatus IN ('F', 'P');
