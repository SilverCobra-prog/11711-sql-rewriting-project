WITH ordered_table AS (
  SELECT l_orderkey, l_discount, l_extendedprice,
    SUM(l_extendedprice) OVER (ORDER BY l_discount) AS cum_length
  FROM lineitem
)
SELECT l_orderkey, l_discount, l_extendedprice, cum_length
FROM ordered_table
WHERE cum_length <= COALESCE((SELECT MIN(cum_length) FROM ordered_table WHERE cum_length > 6), 6);
