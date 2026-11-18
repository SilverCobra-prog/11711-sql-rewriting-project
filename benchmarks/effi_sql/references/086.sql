WITH cte AS (
  SELECT 
    LPAD(EXTRACT(YEAR FROM o_orderdate)::text, 4, '0') || '-' || LPAD(EXTRACT(MONTH FROM o_orderdate)::text, 2, '0') AS month,
    AVG(CASE WHEN o_orderstatus = 'F' THEN 1 ELSE NULL END) AS average
  FROM orders
  GROUP BY 
        EXTRACT(YEAR FROM o_orderdate),
        EXTRACT(MONTH FROM o_orderdate)
)
SELECT 
  month,
  LAG(average) OVER (ORDER BY month) AS average
FROM cte;
