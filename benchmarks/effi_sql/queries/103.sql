SELECT l_returnflag, l_shipdate FROM (SELECT l_returnflag, l_shipdate, ROW_NUMBER() OVER (PARTITION BY l_returnflag ORDER BY l_shipdate) AS rn FROM lineitem) t WHERE rn = 1 ORDER BY l_shipdate;
