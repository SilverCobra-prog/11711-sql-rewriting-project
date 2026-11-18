SELECT
    c.c_name,
    c.c_address,
    s.s_name,
    SUM(o.o_totalprice) AS total
FROM
    customer c
INNER JOIN
    orders o ON c.c_custkey = o.o_custkey
INNER JOIN
    lineitem l ON o.o_orderkey = l.l_orderkey
INNER JOIN
    supplier s ON l.l_suppkey = s.s_suppkey
GROUP BY
    c.c_name,
    c.c_address,
    s.s_name;
