SELECT
    TO_CHAR(snapts, 'YYYY-MM') AS month_year,
    COUNT(DISTINCT sitetie) AS customer_count
FROM 
    plant_record
WHERE 
    snapts IS NOT NULL
GROUP BY 
    TO_CHAR(snapts, 'YYYY-MM')
HAVING 
    COUNT(snapkey) > 1
