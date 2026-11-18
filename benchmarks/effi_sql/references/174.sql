WITH ranked_lineitem AS (
    SELECT 
        l_partkey,
        l_extendedprice,
        l_quantity,
        l_suppkey,
        l_linestatus,
        MAX(l_shipdate) OVER (PARTITION BY l_partkey, l_extendedprice, l_quantity, l_suppkey, l_linestatus) as max_shipdate
    FROM lineitem
)
SELECT 
    l_partkey AS upc_code,
    l_extendedprice AS a_price,
    l_quantity AS a_qty,
    max_shipdate AS f_date,
    l_suppkey AS company_code,
    l_linestatus AS a_cat
FROM ranked_lineitem
GROUP BY l_partkey, l_extendedprice, l_quantity, l_suppkey, l_linestatus, max_shipdate
