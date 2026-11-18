SELECT l1.l_orderkey, l1.l_partkey, l1.l_shipdate
FROM lineitem l1
WHERE l1.l_partkey = 1
  AND NOT EXISTS (
    SELECT 1
    FROM lineitem l2
    WHERE l2.l_orderkey = l1.l_orderkey
      AND l2.l_shipdate > l1.l_shipdate
  )
