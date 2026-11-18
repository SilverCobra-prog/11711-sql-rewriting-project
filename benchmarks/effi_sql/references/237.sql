WITH plant_filter AS (
    SELECT sitekey 
    FROM plants 
    WHERE docstate IN ('1','5','7') 
    AND sitekey NOT IN ('7','13') 
    AND goliveon IS NULL
),
record_filter AS (
    SELECT sitetie, snapkey
    FROM plant_record 
    WHERE snapts BETWEEN CURRENT_DATE - INTERVAL '21 days' AND CURRENT_DATE - INTERVAL '7 days'
    AND sitetie IN (SELECT sitekey FROM plant_filter)
)
SELECT COUNT(Reg) as Reg FROM (
    SELECT COUNT(rf.sitetie) AS Reg  
    FROM record_filter rf
    JOIN operational_metrics om ON rf.snapkey = om.snapops 
    JOIN alert a ON rf.snapkey = a.snapalrt 
    GROUP BY rf.sitetie 
    HAVING COUNT(rf.sitetie) > 1
) z;
