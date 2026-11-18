WITH pre_agg AS MATERIALIZED (SELECT p.p_type, l.l_quantity FROM part p JOIN lineitem l ON p.p_partkey = l.l_partkey) SELECT p_type, SUM(l_quantity) FROM pre_agg GROUP BY p_type;
