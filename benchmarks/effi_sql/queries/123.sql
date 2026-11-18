WITH cteSupplier1Points AS (
    SELECT
        ps1.ps_suppkey AS team,
        CASE
            WHEN ps1.ps_supplycost < ps2.ps_supplycost THEN 3
            WHEN ps1.ps_supplycost = ps2.ps_supplycost THEN 1
            ELSE 0
        END AS points
    FROM
        partsupp ps1
    JOIN
        partsupp ps2 ON ps1.ps_partkey = ps2.ps_partkey AND ps1.ps_suppkey < ps2.ps_suppkey
),
cteSupplier2Points AS (
    SELECT
        ps2.ps_suppkey AS team,
        CASE
            WHEN ps2.ps_supplycost < ps1.ps_supplycost THEN 3
            WHEN ps2.ps_supplycost = ps1.ps_supplycost THEN 1
            ELSE 0
        END AS points
    FROM
        partsupp ps1
    JOIN
        partsupp ps2 ON ps1.ps_partkey = ps2.ps_partkey AND ps1.ps_suppkey < ps2.ps_suppkey
),
cteAllPoints AS (
    SELECT team, points FROM cteSupplier1Points
    UNION ALL
    SELECT team, points FROM cteSupplier2Points
)
SELECT
    s.s_suppkey,
    s.s_name,
    COALESCE(SUM(ap.points), 0) AS total_points
FROM
    supplier s
LEFT OUTER JOIN
    cteAllPoints ap ON ap.team = s.s_suppkey
GROUP BY
    s.s_suppkey,
    s.s_name
ORDER BY
    total_points DESC,
    s.s_suppkey;
