SELECT o_orderstatus, COUNT(*) FROM orders WHERE o_orderstatus IN ('F', 'O', 'P') AND o_orderdate BETWEEN '1995-05-02' AND '1996-03-01' GROUP BY o_orderstatus;
