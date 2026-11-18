SELECT
    p.p_partkey AS id,
    p.p_name AS short_title,
    MAX(CASE WHEN c.rnk = 1 THEN c.classictax END) AS classictax1,
    MAX(CASE WHEN c.rnk = 2 THEN c.classictax END) AS classictax2,
    MAX(CASE WHEN c.rnk = 3 THEN c.classictax END) AS classictax3,
    MAX(CASE WHEN c.rnk = 4 THEN c.classictax END) AS classictax4
FROM part p
INNER JOIN (
    SELECT ps_partkey, ps_supplycost AS classictax,
           ROW_NUMBER() OVER (PARTITION BY ps_partkey ORDER BY ps_supplycost) AS rnk
    FROM partsupp
) c ON c.ps_partkey = p.p_partkey AND c.rnk <= 4
GROUP BY p.p_partkey, p.p_name
ORDER BY p.p_partkey;
