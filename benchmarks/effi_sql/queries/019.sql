SELECT t.*
FROM lineitem t
JOIN LATERAL (
  SELECT count(*) AS cnt,
         sum(CASE WHEN t2.l_linenumber = 4 THEN 1 ELSE 0 END) AS s
  FROM lineitem t2
  WHERE t2.l_orderkey = t.l_orderkey
    AND t2.l_partkey = t.l_partkey
) AS grp ON grp.cnt > 1 AND grp.s > 0;
