select min(iqr), max(iqr)
from (
    select quantile_cont(a, [0.25, 0.5, 0.75]) over (
        order by b asc
        rows between mod(b * 47, 521) preceding and GREATEST(100 - mod(b * 47, 521), 0) following) as iqr
    from rank100
    ) q;
