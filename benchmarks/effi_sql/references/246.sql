SELECT 
    DATE_TRUNC('month', "TimeStamp") as ds_month,
    CASE 
        WHEN COUNT(*) > 0 THEN COUNT(DISTINCT "STATION_name") * 1.0 / COUNT(*)
        ELSE 0 
    END as retention_rate
FROM "Location"
GROUP BY DATE_TRUNC('month', "TimeStamp")
