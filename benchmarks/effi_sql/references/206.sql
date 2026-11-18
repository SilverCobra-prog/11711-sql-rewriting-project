SELECT COUNT(DISTINCT l_partkey), COUNT(DISTINCT l_shipdate), SUM(l_extendedprice) FROM lineitem WHERE l_shipdate BETWEEN '1992-09-01' AND '1992-09-30'
