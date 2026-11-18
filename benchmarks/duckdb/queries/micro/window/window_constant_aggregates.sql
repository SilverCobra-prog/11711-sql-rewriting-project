SELECT sum(sum_v1)
FROM (
	SELECT date, id, v1, v2, v3, quantile(v1, 0.7) OVER (partition by id) AS sum_v1 
	FROM issue6728 
	ORDER BY id, date
) df
;
