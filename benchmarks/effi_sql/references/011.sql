select l.l_suppkey from lineitem l where l.l_shipdate >= date '1995-01-01' and l.l_shipdate < date '1995-01-02' group by l.l_suppkey having bool_and(l.l_returnflag <> 'R');
