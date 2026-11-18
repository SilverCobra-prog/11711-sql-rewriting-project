SELECT (DATE '1970-01-01' + ((((l.l_shipdate - DATE '1970-01-01') + (l.l_commitdate - DATE '1970-01-01'))::double precision / 2) * INTERVAL '1 day'))::date AS avg_date FROM lineitem l;
