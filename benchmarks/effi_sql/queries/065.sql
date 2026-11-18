select c.c_custkey, c.c_name from customer c join (select c2.c_custkey from customer c2 except select o.o_custkey from orders o) d on c.c_custkey = d.c_custkey;
