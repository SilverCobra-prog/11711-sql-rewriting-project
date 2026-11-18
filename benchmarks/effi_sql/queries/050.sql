select c.c_custkey, c.c_name from customer c except select c2.c_custkey, c2.c_name from customer c2 join orders o on c2.c_custkey = o.o_custkey
