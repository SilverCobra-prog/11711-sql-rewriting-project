SELECT count(*)
FROM sales
WHERE sales.date_sk IN (
	SELECT inv.date_sk
	FROM inv
	JOIN (SELECT range AS k, range // 7 AS week FROM range(73049)) d ON inv.date_sk = d.k
	WHERE d.week = 3);
