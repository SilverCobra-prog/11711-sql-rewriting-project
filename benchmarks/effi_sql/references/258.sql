WITH daily_costs AS (
    SELECT pr.sitetie,
           EXTRACT(DOW FROM pr.snapts) AS day_of_week,
           SUM(om.maintcost) AS daily_total
    FROM plant_record pr
    JOIN operational_metrics om ON pr.snapkey = om.snapops
    GROUP BY pr.sitetie, EXTRACT(DOW FROM pr.snapts)
)
SELECT COALESCE(sitetie) AS id,
       MAX(CASE WHEN day_of_week = 1 THEN daily_total END) AS monday,
       MAX(CASE WHEN day_of_week = 2 THEN daily_total END) AS tuesday,
       MAX(CASE WHEN day_of_week = 3 THEN daily_total END) AS wednesday,
       MAX(CASE WHEN day_of_week = 4 THEN daily_total END) AS thursday,
       MAX(CASE WHEN day_of_week = 5 THEN daily_total END) AS friday,
       MAX(CASE WHEN day_of_week = 6 THEN daily_total END) AS saturday,
       MAX(CASE WHEN day_of_week = 0 THEN daily_total END) AS sunday
FROM daily_costs
GROUP BY sitetie
