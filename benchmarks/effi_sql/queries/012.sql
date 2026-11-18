WITH cutoff_date AS ( SELECT MIN(o_orderdate) AS min_date FROM orders )
SELECT
    r.o_orderkey,
    r.o_custkey,
    r.o_orderstatus,
    r.o_totalprice,
    r.o_orderdate,
    r.o_orderpriority,
    r.o_clerk,
    r.o_shippriority,
    r.o_comment
FROM (
    SELECT
        orders.*,
        ROW_NUMBER() OVER(ORDER BY o_orderdate DESC, O_ORDERKEY DESC) as rn
    FROM
        orders
    JOIN
        cutoff_date ON orders.o_orderdate = cutoff_date.min_date
) AS r
WHERE rn <= 3
ORDER BY o_orderdate ASC, O_ORDERKEY ASC
