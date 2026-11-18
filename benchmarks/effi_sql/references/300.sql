SELECT p_name AS name, p_type AS category, MAX(p_retailprice) AS max_score FROM (SELECT p_name, p_type, p_retailprice FROM part WHERE p_retailprice >= 0) AS filtered_parts GROUP BY p_type, p_name;
