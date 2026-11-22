SELECT count(*), sum(length(w))
FROM (
    SELECT i,
           first(CASE WHEN i = 0 THEN repeat('x', 100) ELSE 'x' END) AS w
    FROM range(5000000) t(i)
    GROUP BY i
)
