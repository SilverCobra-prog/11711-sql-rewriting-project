SELECT EXTRACT(MONTH FROM o.o_orderdate) AS month, EXTRACT(YEAR FROM o.o_orderdate) AS year,
       COUNT(CASE WHEN o.o_orderstatus = 'F' THEN 1 END) AS acc_completed,
       COUNT(CASE WHEN o.o_orderstatus = 'O' THEN 1 END) AS acc_start
FROM orders o
GROUP BY EXTRACT(MONTH FROM o.o_orderdate), EXTRACT(YEAR FROM o.o_orderdate);
