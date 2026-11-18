SELECT * FROM lineitem WHERE l_shipdate >= (SELECT MAX(l_shipdate) FROM lineitem) - INTERVAL '7 days';
