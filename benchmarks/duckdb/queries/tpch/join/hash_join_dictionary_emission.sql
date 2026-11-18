SELECT n.n_name, COUNT(*) AS cnt
FROM nation n
JOIN customer c ON hash(n.n_nationkey) = hash(c.c_nationkey)
GROUP BY n.n_name;
