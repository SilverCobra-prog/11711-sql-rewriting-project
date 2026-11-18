SELECT l_shipdate as date, SUM(l_extendedprice) AS Attempt_amount, (SELECT SUM(l_extendedprice) FROM lineitem WHERE l_returnflag = 'R') AS Success_amount FROM lineitem GROUP BY l_shipdate;
