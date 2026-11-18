select g, count(*), min(p), max(p) c from d group by g order by g limit 10;
