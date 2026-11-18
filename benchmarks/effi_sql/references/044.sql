SELECT o.array1, o.array2,
       (SELECT COALESCE(SUM(cardinality(array_positions(o.array2, el1))), 0) > 1
        FROM unnest(o.array1) a1(el1)
       )
FROM (
  SELECT orders.o_orderkey,
         array_agg(lineitem.l_partkey) AS array1,
         array_agg(lineitem.l_suppkey) AS array2
  FROM orders
  JOIN lineitem ON orders.o_orderkey = lineitem.l_orderkey
  GROUP BY orders.o_orderkey
) o;
