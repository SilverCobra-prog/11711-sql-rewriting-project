SELECT grp, sum(i) FROM (SELECT regexp_extract(grp, '[0-9]+') AS grp, i FROM t) GROUP BY grp ORDER BY ALL;
