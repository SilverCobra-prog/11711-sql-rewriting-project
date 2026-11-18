SELECT l_orderkey AS visitor, cardinality(array_agg(DISTINCT l_suppkey)) AS unique_shops FROM lineitem GROUP BY l_orderkey ORDER BY unique_shops DESC;
