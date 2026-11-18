SELECT
    t.id,
    t.short_title,
    t.arr[1] AS classictax1,
    t.arr[2] AS classictax2,
    t.arr[3] AS classictax3,
    t.arr[4] AS classictax4
FROM (
    SELECT
        p.p_partkey AS id,
        p.p_name AS short_title,
        ARRAY(
            SELECT ps.ps_supplycost
            FROM partsupp ps
            WHERE ps.ps_partkey = p.p_partkey
            ORDER BY ps.ps_supplycost
            LIMIT 4
        ) AS arr
    FROM part p
) t
ORDER BY id;
