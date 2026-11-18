SELECT c.c_custkey AS customer_id,
       c.c_name AS customer_name,
       COALESCE(a.grand_total, 0) AS grand_total
FROM customer c
LEFT JOIN (
  SELECT o.o_custkey AS customer_id,
         SUM(o.o_totalprice) AS grand_total
  FROM orders o
  GROUP BY o.o_custkey
) a ON c.c_custkey = a.customer_id
ORDER BY grand_total;
