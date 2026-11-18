select sum(c)
from (
    select count(*) filter (where keep) over (
        order by b asc
        rows between unbounded preceding and current row) as c
    from filtered
    ) q;
