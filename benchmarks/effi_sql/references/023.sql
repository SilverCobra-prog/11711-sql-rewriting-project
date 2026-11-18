SELECT p.p_name, n.total
FROM 
(SELECT SUM(ps.ps_supplycost) as total, ps.ps_partkey
FROM partsupp ps
GROUP BY ps.ps_partkey) n JOIN
part p ON p.p_partkey = n.ps_partkey
