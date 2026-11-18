select l_orderkey, l_partkey from lineitem where l_orderkey in (select l_orderkey from lineitem where l_quantity = 3 group by l_orderkey having count(l_partkey) > 1) and l_quantity = 3;
