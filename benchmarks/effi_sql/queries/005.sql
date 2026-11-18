SELECT
    TableActual.price AS "Final Pricing"
FROM
(
    SELECT
        o.o_orderkey AS ordernumber,
        o.o_custkey AS customerkey,
        o.o_orderstatus AS orderstatus,
        (
            SELECT 
                COALESCE(ROUND(SUM(l.l_extendedprice * (1 - l.l_discount)),2), 0)
            FROM 
                orders o2
                JOIN 
                lineitem l ON o2.o_orderkey = l.l_orderkey 
            WHERE  
                o2.o_orderkey = o.o_orderkey
                AND
                l.l_returnflag = 'R'
        ) AS revenue, 
        ( 
            SELECT 
                COALESCE(ROUND(SUM(l.l_extendedprice * (1 - l.l_discount)),2), 0)
            FROM 
                orders o2
                JOIN 
                lineitem l ON o2.o_orderkey = l.l_orderkey
            WHERE   
                o2.o_orderkey = o.o_orderkey
                AND
                l.l_linestatus = 'F'
        ) AS price,
        ( 
            SELECT 
                COALESCE(ROUND(SUM(l.l_extendedprice * (1 - l.l_discount)),2), 0) 
            FROM 
                orders o2
                JOIN 
                lineitem l ON o2.o_orderkey = l.l_orderkey
            WHERE 
                o2.o_orderkey = o.o_orderkey 
                AND 
                l.l_shipmode IN ('MAIL', 'SHIP')
        ) AS installationcosts

        FROM 
            orders o
        GROUP BY 
            o.o_orderkey,
            o.o_custkey,
            o.o_orderstatus
) AS TableActual
LEFT JOIN
    customer t1 ON TableActual.customerkey = t1.c_custkey
