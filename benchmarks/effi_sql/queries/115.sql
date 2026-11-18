WITH daily_sales AS (
    SELECT 
        o_orderdate,
        SUM(o_totalprice) AS daily_amount
    FROM orders
    GROUP BY o_orderdate
),
indexed_daily_sales AS (
    SELECT 
        o_orderdate,
        daily_amount,
        ROW_NUMBER() OVER (ORDER BY o_orderdate) as row_num
    FROM daily_sales
),
moving_calculations AS (
    SELECT 
        d1.o_orderdate,
        SUM(d2.daily_amount) AS amount,
        ROUND(AVG(d2.daily_amount), 2) AS average_amount
    FROM indexed_daily_sales d1
    JOIN indexed_daily_sales d2 ON d2.row_num BETWEEN d1.row_num - 6 AND d1.row_num
    WHERE d1.row_num >= 7
    GROUP BY d1.o_orderdate
)
SELECT 
    o_orderdate,
    amount,
    average_amount
FROM moving_calculations
ORDER BY o_orderdate
