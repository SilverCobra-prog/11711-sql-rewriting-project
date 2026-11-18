select c.c_custkey, c.c_name from orders o right join customer c on c.c_custkey = o.o_custkey where o.o_custkey is null;
