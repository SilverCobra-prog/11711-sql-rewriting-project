WITH grouped_exams AS MATERIALIZED (
  SELECT l.l_orderkey, p.p_name, COUNT(*) AS test_count
  FROM lineitem l
  JOIN part p ON l.l_partkey = p.p_partkey
  GROUP BY l.l_orderkey, p.p_name
)
SELECT l_orderkey, p_name, test_count
FROM grouped_exams
ORDER BY l_orderkey, p_name;
