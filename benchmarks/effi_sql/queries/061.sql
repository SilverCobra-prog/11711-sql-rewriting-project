SELECT CASE WHEN EXISTS (
    SELECT p_partkey FROM part
    EXCEPT
    SELECT ps_partkey FROM partsupp
    UNION ALL
    SELECT ps_partkey FROM partsupp
    EXCEPT
    SELECT p_partkey FROM part
) THEN 'false' ELSE 'true' END AS result
