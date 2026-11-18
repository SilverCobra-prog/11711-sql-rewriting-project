select l_shipmode as category, (count(*) filter (where l_returnflag = 'R'))::double precision / count(*)::double precision as ratio from lineitem group by l_shipmode order by l_shipmode;
