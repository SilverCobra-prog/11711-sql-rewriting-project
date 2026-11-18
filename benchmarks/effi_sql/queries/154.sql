SELECT l_orderkey, l_discount, l_extendedprice, cum_length
FROM (
  SELECT l_orderkey, l_discount, l_extendedprice,
    SUM(l_extendedprice) OVER (ORDER BY l_discount) AS cum_length
  FROM lineitem
) AS ordered_table
WHERE cum_length <= COALESCE((
  SELECT MIN(cum_length) 
  FROM (
    SELECT l_orderkey, l_discount, l_extendedprice,
      SUM(l_extendedprice) OVER (ORDER BY l_discount) AS cum_length
    FROM lineitem
  ) AS sub
  WHERE cum_length > 6
), 6);
