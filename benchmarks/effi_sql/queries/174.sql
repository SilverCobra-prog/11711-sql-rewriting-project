WITH distinct_groups AS (
    SELECT DISTINCT 
        l_partkey,
        l_extendedprice,
        l_quantity,
        l_suppkey,
        l_linestatus
    FROM lineitem
)
SELECT 
    dg.l_partkey AS upc_code,
    dg.l_extendedprice AS a_price,
    dg.l_quantity AS a_qty,
    MAX(l.l_shipdate) AS f_date,
    dg.l_suppkey AS company_code,
    dg.l_linestatus AS a_cat
FROM distinct_groups dg
JOIN lineitem l ON dg.l_partkey = l.l_partkey 
    AND dg.l_extendedprice = l.l_extendedprice
    AND dg.l_quantity = l.l_quantity
    AND dg.l_suppkey = l.l_suppkey
    AND dg.l_linestatus = l.l_linestatus
GROUP BY 1, 2, 3, 5, 6
