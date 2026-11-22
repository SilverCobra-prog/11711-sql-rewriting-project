SELECT d.bucket, count(*) AS cnt, avg(b.measure) AS avg_measure
FROM fact_a a
JOIN dim d USING (keyid)
JOIN fact_b b USING (keyid)
GROUP BY d.bucket
