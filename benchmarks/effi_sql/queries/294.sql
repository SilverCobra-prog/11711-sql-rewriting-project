SELECT s.*, (s.s_acctbal + COALESCE(g.sum_signed, 0)) AS score
FROM supplier s
LEFT JOIN (
  SELECT s_suppkey, SUM(score_signed) AS sum_signed
  FROM (
    SELECT l_suppkey AS s_suppkey, l_extendedprice AS score_signed FROM lineitem
    UNION ALL
    SELECT l_suppkey AS s_suppkey, -l_extendedprice AS score_signed FROM lineitem
  ) u
  GROUP BY s_suppkey
) g ON g.s_suppkey = s.s_suppkey
WHERE s.s_nationkey = 1;
