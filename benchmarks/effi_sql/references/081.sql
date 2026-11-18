SELECT
    ps.ps_suppkey,
    s.s_nationkey,
    p.p_name,
    TO_CHAR(l.l_shipdate, 'Mon') AS month,
    AVG(l.l_quantity)
FROM
    lineitem AS l
    INNER JOIN partsupp AS ps ON l.l_partkey = ps.ps_partkey AND l.l_suppkey = ps.ps_suppkey
    INNER JOIN supplier AS s ON ps.ps_suppkey = s.s_suppkey
    INNER JOIN part AS p ON l.l_partkey = p.p_partkey
    INNER JOIN orders AS o ON l.l_orderkey = o.o_orderkey
WHERE
    l.l_shipdate > '1995-03-01'
GROUP BY
    ps.ps_suppkey,
    s.s_nationkey,
    p.p_name,
    TO_CHAR(l.l_shipdate, 'Mon');
