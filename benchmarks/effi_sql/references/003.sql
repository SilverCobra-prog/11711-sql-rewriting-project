SELECT t1.* FROM orders AS t1 WHERE t1.o_clerk <> ' ' AND t1.o_orderstatus IN ('F','O');
