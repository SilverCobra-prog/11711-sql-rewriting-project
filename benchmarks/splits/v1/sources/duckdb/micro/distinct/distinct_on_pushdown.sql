SELECT col0
FROM 
(
    SELECT 
    DISTINCT ON (floor(col0))
    *
    FROM t0
    ORDER by col0 DESC
);
