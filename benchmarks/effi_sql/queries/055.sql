SELECT t.c_custkey, COUNT(*) AS totalsentlast180days
FROM (
        SELECT c.c_custkey
        FROM lineitem l
            INNER JOIN orders o ON l.l_orderkey = o.o_orderkey
            INNER JOIN customer c ON o.o_custkey = c.c_custkey
            INNER JOIN nation n ON c.c_nationkey = n.n_nationkey
        WHERE n.n_name IN ('GERMANY', 'FRANCE')
        AND l.l_shipdate >= DATE '1998-12-31' - INTERVAL '180 days'
    ) t
GROUP BY t.c_custkey
