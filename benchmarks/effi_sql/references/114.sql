SELECT l_orderkey, l_shipmode, MAX(l_comment) AS url, MAX(l_extendedprice) AS value FROM lineitem GROUP BY l_orderkey, l_shipmode ORDER BY l_shipmode;
