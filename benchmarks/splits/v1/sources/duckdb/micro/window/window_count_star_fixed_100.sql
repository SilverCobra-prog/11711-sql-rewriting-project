select sum(c)
from (
    select count(*) over (
        order by b asc
        rows between 100 preceding and current row) as c
    from rank100
    ) q;
