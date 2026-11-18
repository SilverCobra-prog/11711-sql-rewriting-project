SELECT c.c_custkey, COUNT(*) AS totalsentlast180days
FROM lineitem l
JOIN orders o ON l.l_orderkey = o.o_orderkey
JOIN customer c ON o.o_custkey = c.c_custkey
WHERE l.l_shipdate >= DATE '1998-12-31' - INTERVAL '180 days'
  AND EXISTS (
    SELECT 1
    FROM nation n
    WHERE n.n_nationkey = c.c_nationkey
      AND n.n_name IN ('GERMANY', 'FRANCE')
  )
GROUP BY c.c_custkey
