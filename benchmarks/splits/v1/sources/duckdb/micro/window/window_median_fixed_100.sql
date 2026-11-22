select sum(m)
from (
    select median(a) over (
        order by b asc
        rows between 100 preceding and current row) as m
    from rank100
    ) q;
