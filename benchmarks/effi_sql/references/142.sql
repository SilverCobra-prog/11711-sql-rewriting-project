select p.p_name from part p left join lineitem l on l.l_partkey = p.p_partkey and l.l_suppkey = 1 where l.l_orderkey is null;
