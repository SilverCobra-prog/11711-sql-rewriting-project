SELECT c_name, COUNT(changed) + 1
FROM (
    SELECT c_name, o_orderkey, c_mktsegment,
           CASE WHEN c_mktsegment <> LAG(c_mktsegment) OVER (PARTITION BY c_name ORDER BY o_orderkey ASC) 
                THEN 1 
           END AS changed
    FROM (
        SELECT c_name, c_mktsegment, o_orderkey
        FROM customer
        JOIN orders ON c_custkey = o_custkey
    ) filtered_data
) t
GROUP BY c_name
