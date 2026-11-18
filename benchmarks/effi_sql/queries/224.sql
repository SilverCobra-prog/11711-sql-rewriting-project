SELECT DISTINCT l_shipdate FROM (SELECT l_shipdate, ROW_NUMBER() OVER (PARTITION BY l_shipdate ORDER BY l_shipdate) as rn FROM lineitem) t WHERE rn = 1;
