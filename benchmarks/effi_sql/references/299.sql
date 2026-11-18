SELECT ROUND(100.0 * COUNT(DISTINCT c.c_custkey) / NULLIF(COUNT(DISTINCT o.o_custkey), 0)) AS browse_to_checkout_percent FROM orders o LEFT JOIN customer c ON o.o_custkey = c.c_custkey;
