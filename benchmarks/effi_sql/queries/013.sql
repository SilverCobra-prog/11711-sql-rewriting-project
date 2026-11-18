SELECT l_returnflag, l_linestatus FROM (SELECT l_returnflag, l_linestatus, ROW_NUMBER() OVER (ORDER BY l_orderkey ASC) as rn FROM lineitem) ranked WHERE rn = 1;
