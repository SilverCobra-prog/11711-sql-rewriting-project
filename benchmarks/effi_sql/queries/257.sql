WITH sample_data AS MATERIALIZED (
    SELECT 
        id,
        CASE WHEN id <= 50 THEN 0 ELSE id END AS value
    FROM generate_series(1, 100) AS id
)
SELECT 
    id,
    value,
    ntile(50) OVER (ORDER BY value) AS ntile_v1,
    CASE WHEN value = 0 THEN 0 ELSE ntile(50) OVER (ORDER BY value) END AS ntile_v2
FROM sample_data
ORDER BY id;
