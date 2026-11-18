SELECT DISTINCT
    pr.snapkey AS REPORT_ID,
    pr.sitetie AS USER_ID,
    om.maintcost::text AS CLIENT_ID
FROM plant_record pr
JOIN operational_metrics om ON pr.snapkey = om.snapops
LEFT JOIN (
    SELECT pr_old.snapkey, pr_old.sitetie, om_old.maintcost::text
    FROM plant_record pr_old
    JOIN operational_metrics om_old ON pr_old.snapkey = om_old.snapops
    WHERE pr_old.snapts < (SELECT MAX(snapts) FROM plant_record) - INTERVAL '7 days'
) old_records ON pr.snapkey = old_records.snapkey 
              AND pr.sitetie = old_records.sitetie 
              AND om.maintcost::text = old_records.maintcost
WHERE pr.snapts >= (SELECT MAX(snapts) FROM plant_record) - INTERVAL '7 days'
  AND old_records.snapkey IS NULL;
