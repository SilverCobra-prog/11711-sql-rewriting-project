-- DDL statements like CREATE INDEX should be run separately.

WITH Supplier1Agg AS (
  SELECT ps1.ps_suppkey, SUM(CASE WHEN ps1.ps_supplycost < ps2.ps_supplycost THEN 3 WHEN ps1.ps_supplycost = ps2.ps_supplycost THEN 1 ELSE 0 END) AS points
  FROM partsupp ps1
  JOIN partsupp ps2 ON ps1.ps_partkey = ps2.ps_partkey AND ps1.ps_suppkey < ps2.ps_suppkey
  GROUP BY ps1.ps_suppkey
),
Supplier2Agg AS (
  SELECT ps2.ps_suppkey, SUM(CASE WHEN ps2.ps_supplycost < ps1.ps_supplycost THEN 3 WHEN ps2.ps_supplycost = ps1.ps_supplycost THEN 1 ELSE 0 END) AS points
  FROM partsupp ps1
  JOIN partsupp ps2 ON ps1.ps_partkey = ps2.ps_partkey AND ps1.ps_suppkey < ps2.ps_suppkey
  GROUP BY ps2.ps_suppkey
),
CombinedPoints AS (
  SELECT COALESCE(s1.ps_suppkey, s2.ps_suppkey) AS team, COALESCE(s1.points, 0) + COALESCE(s2.points, 0) AS points
  FROM Supplier1Agg s1
  FULL OUTER JOIN Supplier2Agg s2 ON s1.ps_suppkey = s2.ps_suppkey
)
SELECT s.s_suppkey, s.s_name, COALESCE(cp.points, 0) AS total_points
FROM supplier s
LEFT JOIN CombinedPoints cp ON s.s_suppkey = cp.team
ORDER BY total_points DESC, s.s_suppkey;
