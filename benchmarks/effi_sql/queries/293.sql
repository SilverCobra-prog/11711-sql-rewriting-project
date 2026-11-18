SELECT *
FROM lineitem
WHERE ctid IN (
  SELECT ctid FROM lineitem WHERE l_suppkey <> 25
  INTERSECT
  SELECT ctid FROM lineitem WHERE l_partkey <> 25
  INTERSECT
  SELECT ctid FROM lineitem WHERE l_orderkey <> 25
  INTERSECT
  SELECT ctid FROM lineitem WHERE l_linenumber <> 25
  INTERSECT
  SELECT ctid FROM lineitem WHERE l_quantity <> 25.00
  INTERSECT
  SELECT ctid FROM lineitem WHERE l_extendedprice <> 25.00
);
