WITH prepared_data AS (
  SELECT
    TO_CHAR(o_orderdate, 'YYYY-MM') AS month_str,
    CASE WHEN o_orderstatus = 'F' THEN 1.0 ELSE NULL END AS is_ready_value
  FROM orders
),
aggregated_data AS (
  SELECT
    month_str AS month,
    AVG(is_ready_value) AS average
  FROM prepared_data
  GROUP BY month_str
)
SELECT
  month,
  LAG(average) OVER (ORDER BY month) AS average
FROM aggregated_data;
