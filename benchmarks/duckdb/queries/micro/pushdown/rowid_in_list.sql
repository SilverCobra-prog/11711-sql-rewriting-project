SELECT l_orderkey, l_linenumber, l_shipdate, l_comment FROM lineitem WHERE rowid IN (500, 1000000, 2000100, 3100000, 5999000) ORDER BY rowid
