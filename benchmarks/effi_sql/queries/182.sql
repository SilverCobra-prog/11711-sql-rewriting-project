SELECT t1.l_partkey as name, EXTRACT(YEAR FROM t1.l_shipdate) as year_no
FROM lineitem t1
INNER JOIN lineitem t2 ON t1.l_partkey = t2.l_partkey AND EXTRACT(YEAR FROM t1.l_shipdate) = EXTRACT(YEAR FROM t2.l_shipdate)
INNER JOIN lineitem t3 ON t1.l_partkey = t3.l_partkey AND EXTRACT(YEAR FROM t1.l_shipdate) = EXTRACT(YEAR FROM t3.l_shipdate)
WHERE t2.l_shipdate = t1.l_shipdate + INTERVAL '1 week'
AND t3.l_shipdate = t1.l_shipdate + INTERVAL '2 weeks';
