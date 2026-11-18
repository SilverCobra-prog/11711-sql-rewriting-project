SELECT s.o_orderkey AS id,
       s.o_orderdate::timestamp AS created_at
FROM orders s
LEFT JOIN LATERAL (
  SELECT o_orderdate::timestamp AS ref_ts
  FROM orders
  WHERE o_orderkey = 1
  LIMIT 1
) r ON true
WHERE s.o_orderdate::timestamp BETWEEN COALESCE(r.ref_ts, TIMESTAMP '1995-01-01') - INTERVAL '2 minutes'
                                  AND COALESCE(r.ref_ts, TIMESTAMP '1995-01-01') + INTERVAL '2 minutes';
