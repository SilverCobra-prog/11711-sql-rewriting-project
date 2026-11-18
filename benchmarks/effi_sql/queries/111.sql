WITH date_ranges AS (
    SELECT 
        l_shipdate,
        SUM(l_extendedprice) AS daily_total,
        l_shipdate - INTERVAL '1 day' AS prev_date,
        l_shipdate + INTERVAL '1 day' AS next_date
    FROM lineitem
    GROUP BY l_shipdate
),
prev_sales AS (
    SELECT dr.l_shipdate, COALESCE(SUM(t.l_extendedprice), 0) AS prev_sum
    FROM date_ranges dr
    LEFT JOIN lineitem t ON t.l_shipdate = dr.prev_date
    GROUP BY dr.l_shipdate
),
next_sales AS (
    SELECT dr.l_shipdate, COALESCE(SUM(t.l_extendedprice), 0) AS next_sum
    FROM date_ranges dr
    LEFT JOIN lineitem t ON t.l_shipdate = dr.next_date
    GROUP BY dr.l_shipdate
)
SELECT 
    dr.l_shipdate,
    dr.daily_total AS CurrentSales,
    dr.daily_total + ps.prev_sum AS total_2_days_prior_sales,
    dr.daily_total + ns.next_sum AS total_2_days_after_sales
FROM date_ranges dr
LEFT JOIN prev_sales ps ON dr.l_shipdate = ps.l_shipdate
LEFT JOIN next_sales ns ON dr.l_shipdate = ns.l_shipdate
