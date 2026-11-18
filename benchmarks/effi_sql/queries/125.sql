WITH ranked_dates AS (
  SELECT
    o.o_orderdate,
    ROW_NUMBER() OVER (ORDER BY o.o_orderdate DESC) as rn
  FROM orders o
  JOIN customer c ON o.o_custkey = c.c_custkey
  WHERE c.c_mktsegment = 'AUTOMOBILE'
)
SELECT
  o_orderdate
FROM ranked_dates
WHERE rn = 1
