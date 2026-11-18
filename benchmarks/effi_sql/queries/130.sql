SELECT COUNT(*) FROM ( SELECT l.l_shipdate FROM lineitem l WHERE l.l_returnflag IN ('N', 'Y') GROUP BY l.l_shipdate HAVING MIN(l.l_returnflag) <> MAX(l.l_returnflag) ) t;
