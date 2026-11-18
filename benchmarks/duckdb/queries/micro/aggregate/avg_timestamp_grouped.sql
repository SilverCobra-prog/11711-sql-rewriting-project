SELECT max(a) FROM (SELECT avg(ts) AS a FROM timestamps GROUP BY g)
