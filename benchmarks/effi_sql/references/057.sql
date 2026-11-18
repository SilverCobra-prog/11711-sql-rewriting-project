with x as 
(select s.s_suppkey as seller_id, sum(l.l_extendedprice * (1 - l.l_discount)) as total
from (select distinct * from lineitem) l
join supplier s on l.l_suppkey = s.s_suppkey
group by s.s_suppkey
)
select seller_id
from x
where total = (select max(total) from x);
