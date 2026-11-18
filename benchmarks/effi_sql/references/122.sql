SELECT TO_CHAR(o_orderdate, 'YYYY-MM') AS month, COUNT(DISTINCT o_custkey) AS count FROM orders GROUP BY month;
