SELECT t.*
FROM lineitem AS t
INNER JOIN (
  SELECT l_orderkey, l_partkey
  FROM lineitem
  GROUP BY l_orderkey, l_partkey
  HAVING count(*) > 1
     AND sum(CASE WHEN l_linenumber = 4 THEN 1 ELSE 0 END) > 0
) AS tt
  ON tt.l_orderkey = t.l_orderkey
  AND tt.l_partkey = t.l_partkey;
