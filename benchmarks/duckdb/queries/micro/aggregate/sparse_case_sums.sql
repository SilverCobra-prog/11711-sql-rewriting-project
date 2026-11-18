SELECT sum(s0+s1+s2+s3+s4+s5+s6) FROM (
    SELECT g,
           sum(CASE WHEN day=0 THEN x END) AS s0,
           sum(CASE WHEN day=1 THEN x END) AS s1,
           sum(CASE WHEN day=2 THEN x END) AS s2,
           sum(CASE WHEN day=3 THEN x END) AS s3,
           sum(CASE WHEN day=4 THEN x END) AS s4,
           sum(CASE WHEN day=5 THEN x END) AS s5,
           sum(CASE WHEN day=6 THEN x END) AS s6
    FROM sparse_sums GROUP BY g
);
