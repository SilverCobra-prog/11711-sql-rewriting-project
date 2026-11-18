WITH max_snapts AS (
    SELECT MAX(snapts) AS max_ts FROM plant_record
),
recent_period AS (
    SELECT pr.snapkey, pr.sitetie, om.maintcost::text
    FROM plant_record pr
    JOIN operational_metrics om ON pr.snapkey = om.snapops
    CROSS JOIN max_snapts ms
    WHERE pr.snapts >= ms.max_ts - INTERVAL '7 days'
),
previous_period AS (
    SELECT pr.snapkey, pr.sitetie, om.maintcost::text
    FROM plant_record pr
    JOIN operational_metrics om ON pr.snapkey = om.snapops
    CROSS JOIN max_snapts ms
    WHERE pr.snapts < ms.max_ts - INTERVAL '7 days'
)
SELECT 
    snapkey AS REPORT_ID,
    sitetie AS USER_ID,
    maintcost AS CLIENT_ID
FROM (
    SELECT snapkey, sitetie, maintcost FROM recent_period
    EXCEPT
    SELECT snapkey, sitetie, maintcost FROM previous_period
) AS new_records;
