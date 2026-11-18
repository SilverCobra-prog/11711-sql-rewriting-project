SELECT t.o_orderkey
FROM orders t
WHERE EXISTS (
  SELECT 1
  FROM (VALUES (1, 5), (10, 14), (100, 104)) AS v(low, high)
  WHERE t.o_orderkey BETWEEN v.low AND v.high
);
