SELECT DISTINCT c_custkey FROM customer c1 WHERE ctid = (SELECT MIN(ctid) FROM customer c2 WHERE c2.c_custkey = c1.c_custkey)
