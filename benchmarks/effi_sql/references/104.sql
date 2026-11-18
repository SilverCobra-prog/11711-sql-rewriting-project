SELECT o_orderdate,
       SUM(CASE WHEN o_orderkey < 100 THEN 1 ELSE 0 END) AS a,
       SUM(CASE WHEN o_orderkey::text LIKE '22%' THEN 1 ELSE 0 END) AS b,
       SUM(CASE WHEN o_orderkey::text LIKE '33%' THEN 1 ELSE 0 END) AS c
FROM orders
WHERE o_orderdate BETWEEN '1995-01-03'::date AND '1995-01-05'::date
GROUP BY o_orderdate;
