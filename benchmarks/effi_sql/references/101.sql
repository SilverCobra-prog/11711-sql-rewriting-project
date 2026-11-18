SELECT o.o_orderdate, o.o_totalprice, o.type FROM (SELECT o_orderdate, o_totalprice, NULL::varchar AS type FROM orders) AS o;
