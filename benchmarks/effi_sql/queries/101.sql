WITH ordered_data AS MATERIALIZED (SELECT o.o_orderdate, o.o_totalprice, NULL::varchar AS type FROM orders o) SELECT o_orderdate, o_totalprice, type FROM ordered_data;
