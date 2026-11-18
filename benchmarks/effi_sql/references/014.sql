SELECT l.l_returnflag, SUM((l.l_linestatus = 'F')::int) AS "F", SUM((l.l_linestatus = 'O')::int) AS "O", SUM((l.l_linestatus = 'P')::int) AS "P" FROM lineitem l GROUP BY l.l_returnflag
