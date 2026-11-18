SELECT n.n_name AS Country, c.c_name AS City
FROM nation n
JOIN region r ON r.r_regionkey = n.n_regionkey
JOIN customer c ON c.c_nationkey = n.n_nationkey
JOIN (
    SELECT c_nationkey, MAX(c_acctbal) AS max_bal
    FROM customer
    WHERE c_acctbal > 1000
    GROUP BY c_nationkey
) max_c ON max_c.c_nationkey = n.n_nationkey AND c.c_acctbal = max_c.max_bal
ORDER BY c.c_acctbal DESC, Country, City
