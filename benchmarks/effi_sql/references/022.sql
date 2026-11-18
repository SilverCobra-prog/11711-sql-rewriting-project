SELECT date_trunc('day', o_orderdate) AS day, COUNT(DISTINCT o_custkey) FROM orders GROUP BY date_trunc('day', o_orderdate)
