WITH successful_orders AS (
    SELECT o_clerk, COUNT(*) * 100 AS percentages
    FROM orders
    WHERE o_orderstatus = 'F'
    GROUP BY o_clerk
),
all_orders AS (
    SELECT o_clerk, COUNT(o_orderstatus) AS total_count
    FROM orders
    GROUP BY o_clerk
)
SELECT 
    COALESCE(s.o_clerk, a.o_clerk) AS runner_id,
    (s.percentages / a.total_count) AS percentages_successful_deliveries
FROM 
    successful_orders s
FULL JOIN 
    all_orders a ON s.o_clerk = a.o_clerk
ORDER BY 
    runner_id
