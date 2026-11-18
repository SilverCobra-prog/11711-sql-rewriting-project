SELECT c.c_name, o.o_totalprice
FROM orders o
JOIN customer c ON o.o_custkey = c.c_custkey
WHERE o.o_orderpriority = '1-URGENT' AND o.o_orderstatus IN ('F', 'P')
  AND NOT EXISTS (
    SELECT 1
    FROM orders o2
    WHERE o2.o_orderpriority = '1-URGENT' AND o2.o_orderstatus IN ('F', 'P')
      AND o2.o_totalprice > o.o_totalprice
  );
