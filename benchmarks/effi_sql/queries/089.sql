select count(distinct a.l_partkey) from lineitem a inner join lineitem b on a.l_partkey = b.l_partkey and a.ctid <> b.ctid;
