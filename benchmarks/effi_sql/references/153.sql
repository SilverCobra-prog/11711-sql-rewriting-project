WITH filtered_orders AS (SELECT * FROM orders WHERE o_orderstatus = 'F') SELECT * FROM filtered_orders ORDER BY GREATEST(o_orderdate, o_orderdate) DESC LIMIT 1;
