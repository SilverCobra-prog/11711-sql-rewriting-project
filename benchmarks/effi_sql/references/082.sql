SELECT s.s_suppkey, s.s_name, ps.ps_supplycost AS current_status
FROM supplier s
INNER JOIN (
    SELECT ps_suppkey, MAX(ps_partkey) AS max_partkey
    FROM partsupp
    GROUP BY ps_suppkey
) latest_ps ON s.s_suppkey = latest_ps.ps_suppkey
INNER JOIN partsupp ps ON latest_ps.max_partkey = ps.ps_partkey AND latest_ps.ps_suppkey = ps.ps_suppkey
ORDER BY s.s_suppkey
