WITH FilteredOrders AS (
    SELECT
        o_orderdate,
        o_orderstatus
    FROM orders
    WHERE o_custkey = 4
),
GroupMarkers AS (
    SELECT
        o_orderdate,
        o_orderstatus,
        CASE WHEN o_orderstatus <> LAG(o_orderstatus, 1, o_orderstatus) OVER (ORDER BY o_orderdate) THEN 1 ELSE 0 END AS is_new_group
    FROM FilteredOrders
),
RunGroups AS (
    SELECT
        o_orderdate,
        o_orderstatus,
        SUM(is_new_group) OVER (ORDER BY o_orderdate) AS run_group
    FROM GroupMarkers
)
SELECT
    o_orderstatus AS Result,
    MIN(o_orderdate) AS StartDate,
    MAX(o_orderdate) AS EndDate,
    COUNT(*) AS Games
FROM RunGroups
GROUP BY o_orderstatus, run_group
HAVING o_orderstatus = 'F'
ORDER BY Games DESC;
