select l.l_orderkey as id, max(l.l_returnflag) as cat from lineitem l group by l.l_orderkey having count(*) = 1 and max(l.l_returnflag) = 'A';
