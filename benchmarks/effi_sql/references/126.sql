WITH time_diff AS (
    SELECT
        (MIN(o_orderdate) FILTER (WHERE o_orderstatus = 'F') -
         MIN(o_orderdate) FILTER (WHERE o_orderstatus = 'O')) AS time_taken
    FROM orders
    WHERE EXISTS (SELECT 1 FROM orders WHERE o_orderstatus = 'F')
      AND EXISTS (SELECT 1 FROM orders WHERE o_orderstatus = 'O')
)
SELECT
    o.o_orderkey,
    td.time_taken
FROM
    orders o
CROSS JOIN
    time_diff td;
