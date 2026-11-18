SELECT l.*, (SELECT MAX(l_shipdate) FROM lineitem) AS date_max FROM lineitem l
