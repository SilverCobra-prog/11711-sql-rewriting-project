select * from lineitem where l_suppkey in (select l_suppkey from lineitem group by l_suppkey having count(distinct l_partkey) > 1) and l_partkey = 123;
