WITH CountryTotalExtendedPrice AS (
  SELECT
    c.c_mktsegment,
    SUM(l.l_extendedprice) AS sum_extendedprice
  FROM
    customer c
    JOIN orders o ON c.c_custkey = o.o_custkey
    JOIN lineitem l ON o.o_orderkey = l.l_orderkey
  GROUP BY
    c.c_mktsegment
),
CountryDistinctCustKeys AS (
  SELECT
    c.c_mktsegment,
    COUNT(DISTINCT c.c_custkey) AS distinct_custkeys
  FROM
    customer c
    JOIN orders o ON c.c_custkey = o.o_custkey
    JOIN lineitem l ON o.o_orderkey = l.l_orderkey
  GROUP BY
    c.c_mktsegment
)
SELECT
  ctep.c_mktsegment,
  (ctep.sum_extendedprice / 60) AS total_minutes,
  ctdk.distinct_custkeys AS total_users,
  (ctep.sum_extendedprice / 60 / NULLIF(ctdk.distinct_custkeys, 0)) AS minutes_per_user
FROM
  CountryTotalExtendedPrice AS ctep
JOIN
  CountryDistinctCustKeys AS ctdk ON ctep.c_mktsegment = ctdk.c_mktsegment;
