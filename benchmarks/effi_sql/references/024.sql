WITH r_orders AS (SELECT DISTINCT l_orderkey FROM lineitem WHERE l_returnflag = 'R') SELECT l.* FROM lineitem l LEFT JOIN r_orders ro ON l.l_orderkey = ro.l_orderkey WHERE ro.l_orderkey IS NULL;
