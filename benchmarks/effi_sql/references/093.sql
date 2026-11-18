SELECT l_extendedprice - COALESCE((SELECT SUM(i.l_extendedprice) FROM lineitem i WHERE i.l_extendedprice < o.l_extendedprice), 0) AS sum_val FROM lineitem o ORDER BY l_extendedprice DESC LIMIT 1;
