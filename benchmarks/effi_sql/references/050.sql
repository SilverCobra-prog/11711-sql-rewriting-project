select c.c_custkey, c.c_name from customer c where not exists(select 1 from orders o where o.o_custkey = c.c_custkey)
