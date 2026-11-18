SELECT o.array1, o.array2,
       (SELECT COALESCE(SUM((SELECT count(*) FROM jsonb_array_elements_text(to_jsonb(o.array2)) b(el2) WHERE b.el2 = a.el1)), 0) > 1
        FROM jsonb_array_elements_text(to_jsonb(o.array1)) a(el1)
       )
FROM (
  SELECT orders.o_orderkey,
         array_agg(lineitem.l_partkey) AS array1,
         array_agg(lineitem.l_suppkey) AS array2
  FROM orders
  JOIN lineitem ON orders.o_orderkey = lineitem.l_orderkey
  GROUP BY orders.o_orderkey
) o;
