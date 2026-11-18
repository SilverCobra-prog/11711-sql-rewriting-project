SELECT CASE
    WHEN EXISTS (
        SELECT 1
        FROM part p
        FULL OUTER JOIN partsupp ps ON p.p_partkey = ps.ps_partkey
        WHERE p.p_partkey IS NULL OR ps.ps_partkey IS NULL
    )
    THEN 'false'
    ELSE 'true'
END AS result
