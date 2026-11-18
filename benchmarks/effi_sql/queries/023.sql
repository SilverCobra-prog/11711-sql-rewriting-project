SELECT p.p_name,
       (SELECT SUM(ps.ps_supplycost)
        FROM partsupp ps
        WHERE ps.ps_partkey = p.p_partkey) AS total
FROM part p
WHERE EXISTS (SELECT 1 FROM partsupp ps2 WHERE ps2.ps_partkey = p.p_partkey);
