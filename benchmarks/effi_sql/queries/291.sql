WITH RECURSIVE date_range AS (
    SELECT MIN(CAST(o.o_orderdate AS DATE))::DATE AS date FROM orders o
    UNION ALL
    SELECT (date + INTERVAL '1 day')::DATE
    FROM date_range
    WHERE date < (SELECT MAX(CAST(o.o_orderdate AS DATE)) FROM orders o)
)
SELECT
    dr.date,
    COALESCE(SUM(o.o_totalprice), 0) AS total_transaction_amount
FROM date_range dr
LEFT JOIN orders o ON dr.date = CAST(o.o_orderdate AS DATE)
GROUP BY dr.date
ORDER BY dr.date;
