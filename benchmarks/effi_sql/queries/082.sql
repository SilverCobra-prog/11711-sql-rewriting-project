SELECT s.s_suppkey, s.s_name, ps.ps_supplycost AS current_status
FROM supplier s
JOIN LATERAL (
    SELECT ps_supplycost
    FROM partsupp ps
    WHERE ps.ps_suppkey = s.s_suppkey
    ORDER BY ps.ps_partkey DESC
    LIMIT 1
) ps ON true
ORDER BY s.s_suppkey
