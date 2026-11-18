SELECT p.p_type, SUM(l.l_quantity) AS sum FROM part p JOIN lineitem l ON p.p_partkey = l.l_partkey GROUP BY p.p_type;
