SELECT COUNT(*) FROM lineitem WHERE l_quantity < 11 OR l_shipdate < DATE '1998-09-02' OR l_receiptdate < DATE '1998-09-23' OR l_tax < 0.05;
