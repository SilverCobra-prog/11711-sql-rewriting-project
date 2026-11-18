SELECT l.*
FROM lineitem l
CROSS JOIN LATERAL (
  SELECT ARRAY(
    SELECT l_receiptdate
    FROM lineitem
    ORDER BY l_receiptdate DESC
    LIMIT 2
  ) AS top_dates
) AS d
WHERE l.l_receiptdate BETWEEN d.top_dates[2] AND d.top_dates[1]
ORDER BY l.l_receiptdate;
