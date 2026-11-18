SELECT l_orderkey, STRING_AGG(l_comment, ',' ORDER BY l_comment) AS output_val FROM lineitem GROUP BY l_orderkey
