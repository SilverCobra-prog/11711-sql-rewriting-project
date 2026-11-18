SELECT COUNT(*) FROM lineitem WHERE l_quantity < 11 AND l_shipdate < DATE '1998-09-02' AND l_receiptdate < DATE '1998-09-23' AND l_tax < 0.05;
