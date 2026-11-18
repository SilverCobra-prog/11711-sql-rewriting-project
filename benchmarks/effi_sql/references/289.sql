WITH pre_aggregated AS (
    SELECT
        DATE_TRUNC('month', snapts) AS month_start,
        sitetie,
        snapkey
    FROM 
        plant_record
    WHERE 
        snapts IS NOT NULL
)
SELECT
    TO_CHAR(month_start, 'YYYY-MM') AS month_year,
    COUNT(DISTINCT sitetie) AS customer_count
FROM 
    pre_aggregated
GROUP BY 
    month_start
HAVING 
    COUNT(snapkey) > 1
