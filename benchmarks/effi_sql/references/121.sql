SELECT * FROM orders WHERE o_totalprice > (SELECT MAX(o_totalprice) FROM orders WHERE o_custkey = 3) OR NOT EXISTS (SELECT 1 FROM orders WHERE o_custkey = 3)
