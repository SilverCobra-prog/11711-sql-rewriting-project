SELECT l.l_orderkey, l.l_partkey, l.l_shipdate
FROM (SELECT *, ROW_NUMBER() OVER (PARTITION BY l_orderkey ORDER BY l_shipdate DESC) AS rn
      FROM lineitem) AS l
WHERE l.rn = 1 AND l.l_partkey = 1
