WITH cte_1 AS (
    SELECT 
        o_clerk AS runner_id,
        (COUNT(o_clerk)) * 100 AS percentages 
    FROM 
        orders 
    WHERE 
        o_orderstatus = 'F' 
    GROUP BY 
        o_clerk
) 
SELECT 
    cte_1.runner_id, 
    (cte_1.percentages / COUNT(o.o_orderstatus)) AS percentages_successful_deliveries 
FROM 
    cte_1 
FULL JOIN 
    orders AS o ON cte_1.runner_id = o.o_clerk 
GROUP BY 
    cte_1.runner_id, cte_1.percentages 
ORDER BY 
    runner_id
