SELECT o_orderkey FROM orders_shuffled WHERE o_orderkey IN (
	SELECT UNNEST(LIST(o_orderkey)) FROM random_orders
) ORDER BY ALL;
