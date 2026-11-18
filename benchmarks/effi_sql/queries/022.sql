SELECT d.day, COUNT(DISTINCT t.o_custkey) FROM (SELECT DISTINCT date_trunc('day', o_orderdate) AS day FROM orders) AS d JOIN orders t ON date_trunc('day', t.o_orderdate) = d.day GROUP BY d.day
