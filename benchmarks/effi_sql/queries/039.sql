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
min_max_avg AS (
    SELECT  
        MIN(l_quantity) AS MIN,
        MAX(l_quantity) AS MAX,
        AVG(l_quantity) AS AVERAGE, 
        stddev(l_quantity) AS STD_DEV 
    FROM t
),
eng_unit AS (
    SELECT MIN(p_container) AS p_container
    FROM t  
),
min_value_time AS (
    SELECT l_shipdate AS TIME_AT_MIN
    FROM t 
    WHERE l_quantity = (SELECT MIN(l_quantity) FROM t)
    ORDER BY l_shipdate ASC
    LIMIT 1
),
max_value_time AS (
    SELECT l_shipdate AS TIME_AT_MAX
    FROM t 
    WHERE l_quantity = (SELECT MAX(l_quantity) FROM t)
    ORDER BY l_shipdate ASC
    LIMIT 1
),
first_logged_value AS (
    SELECT MIN(l_shipdate) as START_RANGE
    FROM t
),
last_logged_value AS (
    SELECT MAX(l_shipdate) AS END_RANGE 
    FROM t
)
SELECT *
FROM min_max_avg
CROSS JOIN eng_unit
CROSS JOIN min_value_time
CROSS JOIN max_value_time
CROSS JOIN first_logged_value
CROSS JOIN last_logged_value;
