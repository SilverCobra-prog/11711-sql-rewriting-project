SELECT l_orderkey as job_id, 
       MAX(CASE WHEN l_comment = 'NO PO' THEN l_receiptdate ELSE NULL END) as no_po_date,
       MAX(CASE WHEN l_comment = 'PO-025780' THEN l_receiptdate ELSE NULL END) as po_date,
       CASE 
         WHEN MAX(CASE WHEN l_comment = 'NO PO' THEN l_receiptdate ELSE NULL END) IS NULL 
              AND MAX(CASE WHEN l_comment = 'PO-025780' THEN l_receiptdate ELSE NULL END) IS NOT NULL THEN true
         WHEN MAX(CASE WHEN l_comment = 'NO PO' THEN l_receiptdate ELSE NULL END) IS NOT NULL 
              AND MAX(CASE WHEN l_comment = 'PO-025780' THEN l_receiptdate ELSE NULL END) IS NULL THEN false
         WHEN MAX(CASE WHEN l_comment = 'NO PO' THEN l_receiptdate ELSE NULL END) IS NULL 
              AND MAX(CASE WHEN l_comment = 'PO-025780' THEN l_receiptdate ELSE NULL END) IS NULL THEN false
         ELSE MAX(CASE WHEN l_comment = 'NO PO' THEN l_receiptdate ELSE NULL END) < 
              MAX(CASE WHEN l_comment = 'PO-025780' THEN l_receiptdate ELSE NULL END)
       END as PO_Issued
FROM lineitem
GROUP BY l_orderkey
ORDER BY l_orderkey;
