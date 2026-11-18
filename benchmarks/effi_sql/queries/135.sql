select distinct l1.id, l1.cat from (select l_orderkey as id, l_returnflag as cat, count(*) over (partition by l_orderkey) as cnt from lineitem) l1 where cnt = 1 and l1.cat = 'A';
