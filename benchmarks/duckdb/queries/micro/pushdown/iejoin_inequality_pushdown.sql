SELECT count(*)
FROM lineitem lhs 
INNER JOIN lineitem rhs
 ON lhs.l_shipdate < rhs.l_receiptdate
AND rhs.l_shipdate < lhs.l_receiptdate
WHERE rhs.l_shipdate = '1992-01-10'::DATE;
