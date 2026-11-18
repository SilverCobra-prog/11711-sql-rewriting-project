SELECT l_shipdate, COUNT(CASE WHEN l_returnflag = 'A' THEN 1 END) AS ZAB_HIP FROM lineitem WHERE l_shipdate = '1994-05-16' AND l_linestatus IN ('F', 'O') GROUP BY l_shipdate;
