SELECT o.o_orderkey AS id,
       o.o_orderdate::timestamp AS created_at
FROM orders o
WHERE o.o_orderdate = COALESCE(
    (SELECT o_orderdate FROM orders WHERE o_orderkey = 1 LIMIT 1),
    DATE '1995-01-01'
);
