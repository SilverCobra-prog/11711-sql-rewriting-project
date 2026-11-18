SELECT
    CAST(o.o_orderdate AS DATE) AS date,
    SUM(o.o_totalprice) AS total_transaction_amount
FROM orders o
GROUP BY CAST(o.o_orderdate AS DATE)
ORDER BY CAST(o.o_orderdate AS DATE);
