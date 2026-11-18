WITH t AS (
    SELECT l_shipdate, l_quantity, p_container 
    FROM lineitem
    JOIN part ON lineitem.l_partkey = part.p_partkey
    WHERE p_name LIKE 'sienna%' 
        AND l_shipdate >= '1995-02-15' 
        AND l_shipdate <= '1995-03-01' 
        AND l_shipmode = 'SHIP'  
        AND l_linestatus = 'F'
),
base AS (
    SELECT 
        MIN(l_quantity) AS MIN,
        MAX(l_quantity) AS MAX,
        AVG(l_quantity) AS AVERAGE,
        stddev(l_quantity) AS STD_DEV,
        MIN(l_shipdate) AS START_RANGE,
        MAX(l_shipdate) AS END_RANGE
    FROM t
)
SELECT 
    b.MIN,
    b.MAX,
    b.AVERAGE,
    b.STD_DEV,
    u.p_container,
    min_time.l_shipdate AS TIME_AT_MIN,
    max_time.l_shipdate AS TIME_AT_MAX,
    b.START_RANGE,
    b.END_RANGE
FROM base b
CROSS JOIN LATERAL (
    SELECT MIN(p_container) AS p_container
    FROM t
) u
CROSS JOIN LATERAL (
    SELECT l_shipdate
    FROM t 
    WHERE l_quantity = b.MIN
    ORDER BY l_shipdate
    LIMIT 1
) min_time
CROSS JOIN LATERAL (
    SELECT l_shipdate
    FROM t 
    WHERE l_quantity = b.MAX
    ORDER BY l_shipdate
    LIMIT 1
) max_time;
