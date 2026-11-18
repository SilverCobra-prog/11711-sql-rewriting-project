WITH materialized_orders AS MATERIALIZED (
    SELECT o_orderkey
    FROM orders
),
materialized_lineitems AS MATERIALIZED (
    SELECT l_orderkey, l_partkey, l_quantity
    FROM lineitem
)
SELECT 
    mo.o_orderkey AS order_id, 
    p.p_name AS item_name, 
    ml.l_quantity AS item_weight
FROM materialized_orders mo
JOIN materialized_lineitems ml ON mo.o_orderkey = ml.l_orderkey
JOIN part p ON ml.l_partkey = p.p_partkey
