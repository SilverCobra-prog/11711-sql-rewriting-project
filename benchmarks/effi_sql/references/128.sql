SELECT c.c_name AS lastname, c.c_acctbal AS salary, n.n_name AS depname FROM customer c LEFT JOIN LATERAL (SELECT n_name FROM nation WHERE n_nationkey = c.c_nationkey) n ON true
