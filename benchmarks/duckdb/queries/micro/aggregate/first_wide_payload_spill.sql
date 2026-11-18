SELECT count(wide) FROM (SELECT DISTINCT ON (k) k, wide FROM docs) s
