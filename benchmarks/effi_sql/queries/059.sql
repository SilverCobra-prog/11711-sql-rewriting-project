SELECT o_orderkey, o_custkey FROM (SELECT o_orderkey, o_custkey, ROW_NUMBER() OVER () as rn FROM orders) t WHERE rn % 1 = 0;
