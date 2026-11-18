SELECT li.l_orderkey, v.mindate AS minimum_date
FROM lineitem li
LEFT JOIN LATERAL (
  SELECT MIN(mindate) AS mindate
  FROM (VALUES (li.l_shipdate), (li.l_commitdate), (li.l_receiptdate)) AS x(mindate)
) v ON true;
