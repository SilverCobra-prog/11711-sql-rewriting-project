SELECT d.o_orderdate,
       COALESCE(a.cnt,0) AS a,
       COALESCE(b.cnt,0) AS b,
       COALESCE(c.cnt,0) AS c
FROM (
  SELECT DISTINCT o_orderdate
  FROM orders
  WHERE o_orderdate BETWEEN '1995-01-03'::date AND '1995-01-05'::date
) d
LEFT JOIN LATERAL (
  SELECT COUNT(*) AS cnt
  FROM orders t
  WHERE t.o_orderdate = d.o_orderdate AND t.o_orderkey < 100
) a ON true
LEFT JOIN LATERAL (
  SELECT COUNT(*) AS cnt
  FROM orders t
  WHERE t.o_orderdate = d.o_orderdate AND t.o_orderkey::text LIKE '22%'
) b ON true
LEFT JOIN LATERAL (
  SELECT COUNT(*) AS cnt
  FROM orders t
  WHERE t.o_orderdate = d.o_orderdate AND t.o_orderkey::text LIKE '33%'
) c ON true
ORDER BY d.o_orderdate;
