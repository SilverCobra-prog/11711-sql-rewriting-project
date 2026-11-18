select orders.*,
       (first_week + floor(extract(epoch from o_orderdate::timestamp - first_week) / (14 * 86400)) * 14 * interval '1 day')::date as biweek
from (select orders.*,
             min(date_trunc('week', o_orderdate)) over () as first_week
      from orders
     ) orders;
