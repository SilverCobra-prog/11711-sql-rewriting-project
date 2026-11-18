WITH min_shipdate AS (SELECT MIN(l_shipdate) AS min_date FROM lineitem) SELECT l.* FROM lineitem l CROSS JOIN min_shipdate WHERE l.l_shipdate = min_shipdate.min_date;
