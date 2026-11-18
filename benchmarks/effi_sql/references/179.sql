SELECT o.o_orderdate AS time, o.o_custkey AS person, MAX(o.o_orderkey) AS id1, MAX(l.l_partkey) AS id2, MAX(l.l_suppkey) AS id3, MAX(ps.ps_partkey) AS id4
FROM (
    SELECT o_orderdate, o_custkey, o_orderkey
    FROM orders
) o
JOIN lineitem l ON o.o_orderkey = l.l_orderkey
JOIN partsupp ps ON l.l_partkey = ps.ps_partkey AND l.l_suppkey = ps.ps_suppkey
GROUP BY o.o_orderdate, o.o_custkey;
