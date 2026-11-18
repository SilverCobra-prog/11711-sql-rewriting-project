SELECT t1.* FROM lineitem t1 INNER JOIN (SELECT l_orderkey, MAX(l_shipdate) AS max_shipdate FROM lineitem GROUP BY l_orderkey) t2 ON t1.l_orderkey = t2.l_orderkey AND t1.l_shipdate = t2.max_shipdate;
