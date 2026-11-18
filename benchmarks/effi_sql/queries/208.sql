SELECT 
    M.Client_ID,
    M.Client,
    SUM(COALESCE(C.Time_spent_h, 0)) + SUM(M.Time_spent_h) AS Total_time
FROM
    (SELECT 
        o.O_CUSTKEY AS Client_ID, 
        c.C_NAME AS Client, 
        SUM(o.O_TOTALPRICE) AS Time_spent_h
    FROM
        ORDERS o
        JOIN CUSTOMER c ON o.O_CUSTKEY = c.C_CUSTKEY
    GROUP BY 1, 2) AS M
    LEFT JOIN
    (SELECT 
        o.O_CUSTKEY AS Client_ID, 
        c.C_NAME AS Client, 
        SUM(o.O_TOTALPRICE) AS Time_spent_h
    FROM
        ORDERS o
        JOIN CUSTOMER c ON o.O_CUSTKEY = c.C_CUSTKEY
    GROUP BY 1, 2) AS C ON C.Client_ID = M.Client_ID
GROUP BY 1, 2
