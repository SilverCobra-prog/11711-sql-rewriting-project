SELECT DISTINCT ON (o_orderkey) o_orderdate AS temporal_start_date, o_orderkey AS report_id, o_totalprice AS report_info_id, o_orderstatus AS status FROM orders ORDER BY o_orderkey, o_orderdate DESC;
