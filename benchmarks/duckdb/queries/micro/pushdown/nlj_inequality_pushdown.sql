FROM lineitem 
WHERE l_orderkey > (SELECT MAX(l_orderkey) - 100 FROM lineitem);
