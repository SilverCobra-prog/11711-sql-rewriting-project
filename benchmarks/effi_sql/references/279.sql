WITH plant_data AS (
    SELECT sitekey, docstate
    FROM plants
    WHERE docstate IS NOT NULL
),
agg_result AS (
    SELECT sitekey as id, ARRAY_AGG(DISTINCT docstate) AS country_array
    FROM plant_data
    GROUP BY sitekey
)
SELECT id, country_array AS table1Country FROM agg_result
UNION ALL
SELECT id, country_array AS table2Country FROM agg_result
