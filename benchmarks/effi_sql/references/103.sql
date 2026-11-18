SELECT l_returnflag, MIN(l_shipdate) AS l_shipdate
FROM lineitem
GROUP BY l_returnflag
ORDER BY MIN(l_shipdate);
