SELECT DISTINCT COUNT(o_orderkey) OVER() FROM orders WHERE o_orderpriority = '1-URGENT' LIMIT 1;
