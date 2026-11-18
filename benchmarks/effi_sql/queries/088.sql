SELECT * FROM orders WHERE EXISTS (SELECT 1 FROM (VALUES ('1-URGENT'), ('2-HIGH'), ('3-MEDIUM')) AS vals(o_orderpriority) WHERE vals.o_orderpriority = orders.o_orderpriority);
