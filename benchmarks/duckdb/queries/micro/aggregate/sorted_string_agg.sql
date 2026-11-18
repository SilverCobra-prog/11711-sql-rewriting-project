SELECT count(*), max(strlen(s)) FROM (
	SELECT g, STRING_AGG(v, ',' ORDER BY r DESC) AS s
	FROM t
	GROUP BY g
)
