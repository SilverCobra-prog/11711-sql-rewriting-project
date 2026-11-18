SELECT l_orderkey, ARRAY_TO_STRING(agg_comments, ',') AS values_
FROM (
    SELECT l_orderkey, ARRAY_AGG(l_comment) AS agg_comments
    FROM lineitem
    GROUP BY l_orderkey
) AS pre_agg
