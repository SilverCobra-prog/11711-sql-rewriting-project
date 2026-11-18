SELECT sum(a_1 + a_2 + b_1 + b_2)
FROM (
	SELECT
	  LAG(a, 1) OVER () AS a_1,
	  LAG(a, 2) OVER () AS a_2,
	  LAG(b, 1) OVER () AS b_1,
	  LAG(b, 2) OVER () AS b_2
	FROM df
) t
;
