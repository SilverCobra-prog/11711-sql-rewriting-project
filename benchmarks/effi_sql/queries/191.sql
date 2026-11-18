SELECT o.l_orderkey as job_id,
       no_po.max_receipt as no_po_date,
       po.max_receipt as po_date,
       CASE 
         WHEN no_po.max_receipt IS NULL AND po.max_receipt IS NOT NULL THEN true
         WHEN no_po.max_receipt IS NOT NULL AND po.max_receipt IS NULL THEN false
         WHEN no_po.max_receipt IS NULL AND po.max_receipt IS NULL THEN false
         ELSE no_po.max_receipt < po.max_receipt
       END as PO_Issued
FROM (SELECT DISTINCT l_orderkey FROM lineitem) o
LEFT JOIN LATERAL (
    SELECT MAX(l_receiptdate) as max_receipt
    FROM lineitem
    WHERE l_orderkey = o.l_orderkey AND l_comment = 'NO PO'
) no_po ON true
LEFT JOIN LATERAL (
    SELECT MAX(l_receiptdate) as max_receipt
    FROM lineitem
    WHERE l_orderkey = o.l_orderkey AND l_comment = 'PO-025780'
) po ON true
ORDER BY o.l_orderkey;
