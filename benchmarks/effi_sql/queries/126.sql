WITH min_times AS (
  SELECT
    MAX(CASE WHEN o_orderstatus = 'F' THEN min_time END) AS c_min_time,
    MAX(CASE WHEN o_orderstatus = 'O' THEN min_time END) AS a_min_time
  FROM (
    SELECT MIN(o_orderdate) OVER (PARTITION BY o_orderstatus) AS min_time, o_orderstatus
    FROM orders
  ) AS sub_all
)
SELECT
  o.o_orderkey,
  (mt.c_min_time - mt.a_min_time) AS time_taken
FROM orders o
CROSS JOIN min_times mt;
