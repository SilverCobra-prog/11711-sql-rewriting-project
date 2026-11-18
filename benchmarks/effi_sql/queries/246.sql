SELECT 
    ds_month,
    unique_stations * 1.0 / total_records as retention_rate
FROM (
    SELECT 
        DATE_TRUNC('month', "TimeStamp") as ds_month,
        COUNT(DISTINCT "STATION_name") as unique_stations,
        COUNT(*) as total_records
    FROM "Location"
    GROUP BY DATE_TRUNC('month', "TimeStamp")
) aggregated
