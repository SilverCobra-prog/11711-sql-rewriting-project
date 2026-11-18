WITH cutoff_date AS (
    SELECT MIN(O_ORDERDATE) AS min_date FROM ORDERS
),
latest_rows AS (
    SELECT 
        ORDERS.* 
    FROM 
        ORDERS 
    WHERE 
        O_ORDERDATE = (SELECT min_date FROM cutoff_date)
    ORDER BY 
        O_ORDERDATE DESC, O_ORDERKEY DESC
    LIMIT 3
)
SELECT 
    latest_rows.* 
FROM 
    latest_rows 
ORDER BY 
    latest_rows.O_ORDERDATE ASC, latest_rows.O_ORDERKEY ASC;
