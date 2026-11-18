SELECT DISTINCT o_orderpriority, o_clerk
FROM (
    SELECT o_orderpriority, o_clerk, 
           COUNT(*) OVER (PARTITION BY o_orderpriority, o_clerk) as group_count
    FROM orders
) sub
WHERE group_count > 1;
