SELECT o.o_orderkey AS order_id, p.p_name AS item_name, l.l_quantity AS item_weight
FROM orders o
JOIN lineitem l ON o.o_orderkey = l.l_orderkey
JOIN part p ON l.l_partkey = p.p_partkey
