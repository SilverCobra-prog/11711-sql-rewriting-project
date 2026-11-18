select t.*, m.mode
from orders t
left join lateral (
  select l.l_shipmode as mode
  from lineitem l
  where l.l_orderkey = t.o_orderkey
  group by l.l_shipmode
  order by count(*) desc, l.l_shipmode
  limit 1
) m on true;
