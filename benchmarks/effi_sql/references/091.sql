WITH bounds(low, high) AS (
  VALUES (1, 5), (10, 14), (100, 104)
)
SELECT t.o_orderkey
FROM orders t
JOIN bounds b ON t.o_orderkey BETWEEN b.low AND b.high;
