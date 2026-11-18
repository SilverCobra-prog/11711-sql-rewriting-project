SELECT id, event, parameter FROM (SELECT l.l_orderkey AS id, l.l_shipmode AS event, l.l_comment AS parameter, row_number() OVER () AS rn FROM lineitem l) t ORDER BY rn;
