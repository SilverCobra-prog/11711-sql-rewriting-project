WITH filtered_lineitems AS (
    SELECT
        l.l_partkey,
        l.l_suppkey,
        l.l_shipdate,
        l.l_quantity
    FROM
        lineitem AS l
        INNER JOIN orders AS o ON l.l_orderkey = o.o_orderkey
    WHERE
        l.l_shipdate > '1995-03-01'
)
SELECT
    ps.ps_suppkey,
    s.s_nationkey,
    p.p_name,
    TO_CHAR(fl.l_shipdate, 'Mon') AS month,
    AVG(fl.l_quantity)
FROM
    partsupp AS ps
    INNER JOIN supplier AS s ON ps.ps_suppkey = s.s_suppkey
    INNER JOIN part AS p ON ps.ps_partkey = p.p_partkey
    INNER JOIN filtered_lineitems AS fl ON ps.ps_partkey = fl.l_partkey AND ps.ps_suppkey = fl.l_suppkey
GROUP BY
    ps.ps_suppkey,
    s.s_nationkey,
    p.p_name,
    TO_CHAR(fl.l_shipdate, 'Mon');
