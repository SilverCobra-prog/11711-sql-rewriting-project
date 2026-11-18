WITH DATA AS MATERIALIZED (
    SELECT o_orderpriority, o_clerk, o_comment
    FROM orders
    WHERE o_orderkey > 0 AND o_orderstatus = 'O' AND NOT o_comment = 'string'
)
SELECT
    o_orderpriority,
    o_clerk,
    CASE
        WHEN o_comment IS NULL THEN 'other_string'
        WHEN o_comment = 'another_value' THEN 'some_string'
        ELSE 'default'
    END
FROM data;
