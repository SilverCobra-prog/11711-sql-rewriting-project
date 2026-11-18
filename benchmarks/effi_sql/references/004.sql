WITH cte AS (
  SELECT l_returnflag, l_quantity, l_orderkey
  FROM lineitem
)
SELECT 
  l_orderkey,
  MAX(CASE WHEN l_returnflag = 'R' THEN l_quantity END) AS A,
  MAX(CASE WHEN l_returnflag = 'A' THEN l_quantity END) AS B,
  MAX(CASE WHEN l_returnflag = 'N' THEN l_quantity END) AS V
FROM cte
GROUP BY l_orderkey
