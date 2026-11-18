SELECT li.l_orderkey,
       CASE
         WHEN li.l_shipdate IS NULL AND li.l_commitdate IS NULL THEN li.l_receiptdate
         WHEN li.l_shipdate IS NULL AND li.l_receiptdate IS NULL THEN li.l_commitdate
         WHEN li.l_commitdate IS NULL AND li.l_receiptdate IS NULL THEN li.l_shipdate
         WHEN li.l_shipdate IS NULL THEN LEAST(li.l_commitdate, li.l_receiptdate)
         WHEN li.l_commitdate IS NULL THEN LEAST(li.l_shipdate, li.l_receiptdate)
         WHEN li.l_receiptdate IS NULL THEN LEAST(li.l_shipdate, li.l_commitdate)
         ELSE LEAST(li.l_shipdate, li.l_commitdate, li.l_receiptdate)
       END AS minimum_date
FROM lineitem li;
