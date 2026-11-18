SELECT * FROM lineitem WHERE l_shipmode LIKE '%RAIL%' OR l_comment ~ 'unusual|express|pending|accounts' ORDER BY l_orderkey, l_shipdate;
