SELECT l_returnflag, l_linestatus, SUM(l_quantity) FROM lineitem GROUP BY ROLLUP(l_returnflag, l_linestatus) ORDER BY ALL;
