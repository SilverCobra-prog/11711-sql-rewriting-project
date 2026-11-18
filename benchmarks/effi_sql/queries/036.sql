SELECT 
    Result,
    StartDate,
    EndDate,
    Games
FROM (
    SELECT
        o_orderstatus AS Result,
        MIN(o_orderdate) AS StartDate,
        MAX(o_orderdate) AS EndDate,
        COUNT(*) AS Games
    FROM (
        SELECT
            GR.o_orderstatus,
            GR.o_orderdate,
            (SELECT COUNT(*)
             FROM ORDERS G
             WHERE G.o_orderstatus <> GR.o_orderstatus
               AND G.o_orderdate <= GR.o_orderdate) AS RunGroup
        FROM ORDERS GR
        WHERE GR.o_custkey = 4
    ) AS DerivedOrdersWithRunGroup
    GROUP BY o_orderstatus, RunGroup
) AS GroupedResults
WHERE Result = 'F'
ORDER BY Games DESC;
