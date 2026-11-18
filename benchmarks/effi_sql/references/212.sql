SELECT DISTINCT o1.o_orderpriority, o1.o_clerk
FROM orders o1
WHERE EXISTS (
    SELECT 1
    FROM orders o2
    WHERE o2.o_orderpriority = o1.o_orderpriority
      AND o2.o_clerk = o1.o_clerk
      AND o2.o_orderkey <> o1.o_orderkey
);
