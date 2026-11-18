WITH filtered_lineitems AS (
  SELECT l_suppkey, l_shipdate, l_quantity
  FROM lineitem
  WHERE EXTRACT(YEAR FROM l_shipdate) >= 1984 AND l_quantity >= 0
)
SELECT s_name AS site_name, EXTRACT(YEAR FROM l_shipdate) AS survey_year, AVG(l_quantity) AS snow_depth
FROM supplier
JOIN filtered_lineitems ON s_suppkey = l_suppkey
WHERE s_name IS NOT NULL
GROUP BY EXTRACT(YEAR FROM l_shipdate), s_name
ORDER BY s_name
