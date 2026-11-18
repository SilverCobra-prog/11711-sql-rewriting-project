WITH top_dates AS (
  SELECT l_receiptdate,
         ROW_NUMBER() OVER (ORDER BY l_receiptdate DESC) as rn
  FROM lineitem
  ORDER BY l_receiptdate DESC
  LIMIT 2
)
SELECT l.*
FROM lineitem l
WHERE l.l_receiptdate BETWEEN (SELECT l_receiptdate FROM top_dates WHERE rn = 2) AND (SELECT l_receiptdate FROM top_dates WHERE rn = 1)
ORDER BY l.l_receiptdate;
