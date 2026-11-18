WITH aggregated AS (
    SELECT MAX(L_RECEIPTDATE) AS max_receiptdate, L_ORDERKEY
    FROM LINEITEM
    GROUP BY L_ORDERKEY
),
ranked AS (
    SELECT 
        max_receiptdate, 
        L_ORDERKEY,
        ROW_NUMBER() OVER (ORDER BY max_receiptdate DESC, L_ORDERKEY) as rnk
    FROM aggregated
)
SELECT max_receiptdate, L_ORDERKEY
FROM ranked
WHERE rnk <= 10
ORDER BY max_receiptdate DESC, L_ORDERKEY
