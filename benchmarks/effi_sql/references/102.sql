SELECT l.l_orderkey AS event_key, l.l_partkey AS c1, l.l_suppkey AS c2, l.l_linenumber AS c3 FROM lineitem l GROUP BY l.l_orderkey, l.l_partkey, l.l_suppkey, l.l_linenumber
