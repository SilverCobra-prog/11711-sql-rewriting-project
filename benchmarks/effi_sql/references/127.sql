SELECT sub.id, sub.event, sub.parameter FROM (SELECT l.l_orderkey AS id, l.l_shipmode AS event, l.l_comment AS parameter FROM lineitem l) AS sub;
