SELECT t0.l_orderkey, MIN(t1.l_shipdate) AS l_shipdate FROM lineitem t0 INNER JOIN lineitem t1 ON t1.l_orderkey = t0.l_orderkey GROUP BY t0.l_orderkey
