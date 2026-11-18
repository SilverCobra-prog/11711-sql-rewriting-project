SELECT count(*), count(d2.label), min(d2.label), max(d2.label)
FROM fact f
JOIN dim d ON f.dim_key = d.dim_key
JOIN dim2 d2 ON d.code = d2.code
