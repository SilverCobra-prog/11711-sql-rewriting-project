WITH pre_aggregated AS (
  SELECT 
    l_suppkey,
    EXTRACT(YEAR FROM l_shipdate) AS survey_year,
    AVG(l_quantity) AS avg_quantity,
    COUNT(*) AS count_items
  FROM lineitem
  WHERE EXTRACT(YEAR FROM l_shipdate) >= 1984 AND l_quantity >= 0
  GROUP BY l_suppkey, EXTRACT(YEAR FROM l_shipdate)
)
SELECT s_name AS site_name, survey_year, avg_quantity AS snow_depth
FROM supplier
JOIN pre_aggregated ON s_suppkey = l_suppkey
WHERE s_name IS NOT NULL
ORDER BY s_name
