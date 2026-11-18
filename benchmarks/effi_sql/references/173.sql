SELECT * FROM lineitem WHERE l_shipdate = (SELECT MIN(l_shipdate) FROM lineitem);
