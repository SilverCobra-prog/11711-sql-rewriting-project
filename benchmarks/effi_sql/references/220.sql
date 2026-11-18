SELECT (COUNT(l_returnflag) FILTER (WHERE l_returnflag = 'R') * 100) / COUNT(l_shipdate) FILTER (WHERE l_shipdate BETWEEN '1992-01-01' AND '1998-12-31') FROM lineitem;
