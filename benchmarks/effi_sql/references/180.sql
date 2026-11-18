WITH temptable (max_extendedprice) AS (
    SELECT MAX(L_EXTENDEDPRICE) AS max_extendedprice 
    FROM LINEITEM
)
SELECT MAX(L_QUANTITY), MAX(L_EXTENDEDPRICE) 
FROM LINEITEM, temptable 
WHERE L_EXTENDEDPRICE = temptable.max_extendedprice;
