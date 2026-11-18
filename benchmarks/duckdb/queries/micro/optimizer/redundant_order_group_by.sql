SELECT count(*) FROM (SELECT g, count(*), max(v) FROM (SELECT g, v FROM t ORDER BY v) GROUP BY g);
