SELECT SUM((l_returnflag = 'R')::integer * (l_linestatus = 'F')::integer * (l_discount > 0)::integer) FROM lineitem;
