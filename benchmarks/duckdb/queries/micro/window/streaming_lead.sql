SELECT sum(a_1 + a_2 + b_1 + b_2)
FROM (
	SELECT
	  LEAD(a, 1) OVER () AS a_1,
	  LEAD(a, 2) OVER () AS a_2,
	  LEAD(b, 1) OVER () AS b_1,
	  LEAD(b, 2) OVER () AS b_2
	FROM df
) t
;
