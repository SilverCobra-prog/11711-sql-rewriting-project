WITH filtered_lineitem AS (
    SELECT l_orderkey, l_comment
    FROM lineitem
    WHERE l_comment IS NOT NULL  -- Though null fraction is 0%, optimizer may benefit
)
SELECT l_orderkey, STRING_AGG(l_comment, ',') AS values_
FROM filtered_lineitem
GROUP BY l_orderkey
