WITH daily_sales AS (
    SELECT
        o_orderdate,
        SUM(o_totalprice) AS daily_amount
    FROM orders
    GROUP BY o_orderdate
),
moving_avg AS (
    SELECT
        o_orderdate,
        SUM(daily_amount) OVER (ORDER BY o_orderdate ROWS BETWEEN 6 PRECEDING AND CURRENT ROW) AS amount,
        ROUND(AVG(daily_amount) OVER (ORDER BY o_orderdate ROWS BETWEEN 6 PRECEDING AND CURRENT ROW), 2) AS average_amount,
        ROW_NUMBER() OVER (ORDER BY o_orderdate) as row_num
    FROM daily_sales
)
SELECT
    o_orderdate,
    amount,
    average_amount
FROM moving_avg
WHERE row_num >= 7
ORDER BY o_orderdate
