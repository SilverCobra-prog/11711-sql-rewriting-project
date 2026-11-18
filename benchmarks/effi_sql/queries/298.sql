SELECT Country, City
FROM
(
    SELECT
      n.n_name AS Country
    , n.n_nationkey AS CountryCode
    , r.r_name AS Region
    , c.c_name AS City
    , c.c_acctbal AS CityPopulation
    , DENSE_RANK() OVER (PARTITION BY n.n_nationkey ORDER BY c.c_acctbal DESC) AS Rnk
    FROM nation AS n
    JOIN region AS r ON r.r_regionkey = n.n_regionkey
    JOIN customer AS c ON c.c_nationkey = n.n_nationkey
) q
WHERE Rnk = 1
  AND CityPopulation > 1000
ORDER BY CityPopulation DESC, Country, City
