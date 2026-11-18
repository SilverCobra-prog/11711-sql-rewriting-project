WITH RECURSIVE unique_groups AS (
  SELECT l_orderkey, l_extendedprice, l_comment,
         ROW_NUMBER() OVER (ORDER BY l_orderkey, l_extendedprice, l_comment) AS rn
  FROM lineitem
),
duplicate_invs AS (
  SELECT g1.l_orderkey
  FROM unique_groups g1
  JOIN unique_groups g2 ON g1.l_orderkey = g2.l_orderkey
  WHERE g1.rn < g2.rn AND (g1.l_extendedprice != g2.l_extendedprice OR g1.l_comment != g2.l_comment)
)
SELECT COUNT(*) FROM (SELECT DISTINCT l_orderkey FROM duplicate_invs) t;
