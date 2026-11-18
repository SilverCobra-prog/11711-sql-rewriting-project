SELECT o.*, c.* FROM orders o, LATERAL (SELECT * FROM customer WHERE c_custkey = o.o_custkey LIMIT ALL) c
