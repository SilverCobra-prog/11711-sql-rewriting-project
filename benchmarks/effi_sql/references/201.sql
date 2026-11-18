SELECT * FROM lineitem WHERE l_returnflag = 'A' AND ((l_linenumber = 1 AND l_shipdate >= '1992-01-02') OR (l_linenumber = 2 AND l_shipdate >= '1992-01-03'));
