SELECT 
 d.year_value AS year,
 d.month_value AS month,
 COUNT(DISTINCT o.o_custkey) AS total_customers
FROM (
  SELECT DISTINCT 
   EXTRACT(YEAR FROM o_orderdate) AS year_value,
   EXTRACT(MONTH FROM o_orderdate) AS month_value,
   DATE_TRUNC('month', o_orderdate)::DATE AS month_bucket
  FROM orders
) AS d
JOIN orders AS o ON DATE_TRUNC('month', o.o_orderdate)::DATE = d.month_bucket
JOIN customer AS c ON o.o_custkey = c.c_custkey
GROUP BY d.year_value, d.month_value
ORDER BY d.year_value ASC, d.month_value ASC
