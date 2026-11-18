SELECT (SELECT count(*) FROM orders) as my_val, (SELECT count(*) FROM orders) / 2 as half, (SELECT count(*) FROM orders) * 2 as doubleit
