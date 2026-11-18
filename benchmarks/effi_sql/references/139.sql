SELECT l_returnflag FROM lineitem GROUP BY l_returnflag HAVING COUNT(CASE WHEN l_linestatus = 'F' THEN 1 END) = COUNT(*) AND COUNT(*) > 0;
