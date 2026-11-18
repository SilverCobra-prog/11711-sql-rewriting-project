SELECT o_custkey, COUNT(CASE WHEN o_orderpriority = '1-URGENT' THEN o_orderkey END) FROM orders GROUP BY o_custkey HAVING COUNT(CASE WHEN o_orderpriority = '5-LOW' THEN o_orderkey END) = 0;
