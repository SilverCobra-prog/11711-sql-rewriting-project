select min(iqr), max(iqr)
from (
    select quantile_cont(a, [0.25, 0.5, 0.75]) over (
        order by b asc
        rows between 100 preceding and current row) as iqr
    from rank100
    ) q;
