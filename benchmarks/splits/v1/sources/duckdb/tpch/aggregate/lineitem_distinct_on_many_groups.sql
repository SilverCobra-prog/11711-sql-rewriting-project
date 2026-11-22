SELECT AVG(l_orderkey), AVG(l_extendedprice)
FROM (
  SELECT DISTINCT ON (l_orderkey) l_orderkey, l_extendedprice
  FROM lineitem
  ORDER BY l_orderkey, l_extendedprice DESC
) l;
