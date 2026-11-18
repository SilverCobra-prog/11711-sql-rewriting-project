SELECT DISTINCT ON (p_type, p_name) p_name AS name, p_type AS category, MAX(p_retailprice) OVER (PARTITION BY p_type, p_name) AS max_score FROM part;
