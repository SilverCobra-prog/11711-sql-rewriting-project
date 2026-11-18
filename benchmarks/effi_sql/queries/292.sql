SELECT o_orderstatus, SUM(CASE WHEN o_orderdate BETWEEN '1995-05-02' AND '1996-03-01' THEN 1 ELSE 0 END) AS count FROM orders WHERE o_orderstatus IN ('F', 'O', 'P') GROUP BY o_orderstatus;
