SELECT count(*)
FROM inv
JOIN (SELECT range AS k, range // 7 AS week FROM range(73049)) d ON inv.date_sk = d.k
JOIN sales s ON s.item_sk = inv.item_sk
WHERE d.week = 3;
