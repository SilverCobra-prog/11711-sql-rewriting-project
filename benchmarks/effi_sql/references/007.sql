SELECT 
 EXTRACT(YEAR FROM o.o_orderdate) AS year,
 EXTRACT(MONTH FROM o.o_orderdate) AS month,
 COUNT(DISTINCT o.o_custkey) AS total_customers
FROM orders AS o
JOIN customer AS c
ON o.o_custkey = c.c_custkey
GROUP BY year, month
ORDER BY year ASC, month ASC
