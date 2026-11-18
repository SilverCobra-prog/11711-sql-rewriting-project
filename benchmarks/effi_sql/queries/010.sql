SELECT t.o_orderstatus FROM orders t INNER JOIN (VALUES ('O'), ('F'), ('P')) AS v(val) ON t.o_orderstatus = v.val
