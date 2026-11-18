WITH daily_sales AS (
    SELECT l_shipdate, SUM(l_extendedprice) AS daily_total
    FROM lineitem
    GROUP BY l_shipdate
)
SELECT 
    l_shipdate,
    daily_total AS CurrentSales,
    SUM(daily_total) OVER (
        ORDER BY l_shipdate 
        RANGE BETWEEN INTERVAL '1 day' PRECEDING AND CURRENT ROW
    ) AS total_2_days_prior_sales,
    SUM(daily_total) OVER (
        ORDER BY l_shipdate 
        RANGE BETWEEN CURRENT ROW AND INTERVAL '1 day' FOLLOWING
    ) AS total_2_days_after_sales
FROM daily_sales
