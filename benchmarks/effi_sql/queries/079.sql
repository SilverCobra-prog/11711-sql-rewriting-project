SELECT o_orderkey FROM (SELECT o_orderkey, ROW_NUMBER() OVER (PARTITION BY o_orderkey ORDER BY o_orderkey) AS rn FROM orders) t WHERE rn = 1;
