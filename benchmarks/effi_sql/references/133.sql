SELECT l.l_shipdate, COUNT(l.l_partkey) FROM lineitem l WHERE l.l_shipdate BETWEEN '1995-03-01' AND '1995-03-31' GROUP BY l.l_shipdate ORDER BY l.l_shipdate;
