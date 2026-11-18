SELECT count(s) FROM (SELECT g, list(v) AS s FROM src GROUP BY g);
