SELECT l_shipdate, SUM(CASE WHEN l_returnflag = 'A' THEN 1 ELSE 0 END) AS ZAB_HIP FROM lineitem WHERE l_shipdate = '1994-05-16' AND (l_linestatus = 'F' OR l_linestatus = 'O') GROUP BY l_shipdate;
