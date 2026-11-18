WITH total_orders AS (
  SELECT COUNT(*) as total_count FROM orders
)
SELECT 
    s.s_suppkey as warehouse_id,
    CONCAT(n.n_name, ': ', s.s_name) as warehouse_name,
    COUNT(o.o_orderkey) as number_of_orders,
    t.total_count as total_orders,
    CASE
      WHEN COUNT(o.o_orderkey)::decimal / t.total_count <= 0.20
      THEN 'fulfilled 0-20% of Orders'
      WHEN COUNT(o.o_orderkey)::decimal / t.total_count >= 0.20
      AND COUNT(o.o_orderkey)::decimal / t.total_count <= 0.60
      THEN 'fulfilled 21-60% of Orders'
    ELSE 'fulfilled more than 60% of orders'
    END AS fulfillment_summary
FROM supplier s
LEFT JOIN nation n ON s.s_nationkey = n.n_nationkey
LEFT JOIN orders o ON o.o_custkey = s.s_suppkey
CROSS JOIN total_orders t
GROUP BY
  s.s_suppkey,
  warehouse_name,
  t.total_count
HAVING COUNT(o.o_orderkey) > 0
