SELECT c.c_custkey FROM customer c LEFT JOIN orders o ON c.c_custkey = o.o_custkey AND o.o_orderstatus = 'F' WHERE c.c_mktsegment = 'BUILDING' AND o.o_custkey IS NULL
