SELECT COALESCE(df.sitetie, df1.sitetie, df2.sitetie, df3.sitetie, df4.sitetie, df5.sitetie, df6.sitetie) AS id, 
       df.monday, df1.tuesday, df2.wednesday, df3.thursday, df4.friday, df5.saturday, df6.sunday
FROM 
    (
        SELECT pr.sitetie, SUM(om.maintcost) AS monday
        FROM plant_record pr
        JOIN operational_metrics om ON pr.snapkey = om.snapops
        WHERE EXTRACT(DOW FROM pr.snapts) = 1
        GROUP BY pr.sitetie
    ) AS df
    FULL JOIN
    (
        SELECT pr.sitetie, SUM(om.maintcost) AS tuesday
        FROM plant_record pr
        JOIN operational_metrics om ON pr.snapkey = om.snapops
        WHERE EXTRACT(DOW FROM pr.snapts) = 2
        GROUP BY pr.sitetie
    ) AS df1
    ON df.sitetie = df1.sitetie
    FULL JOIN
    (
        SELECT pr.sitetie, SUM(om.maintcost) AS wednesday
        FROM plant_record pr
        JOIN operational_metrics om ON pr.snapkey = om.snapops
        WHERE EXTRACT(DOW FROM pr.snapts) = 3
        GROUP BY pr.sitetie
    ) AS df2
    ON COALESCE(df.sitetie, df1.sitetie) = df2.sitetie
    FULL JOIN
    (
        SELECT pr.sitetie, SUM(om.maintcost) AS thursday
        FROM plant_record pr
        JOIN operational_metrics om ON pr.snapkey = om.snapops
        WHERE EXTRACT(DOW FROM pr.snapts) = 4
        GROUP BY pr.sitetie
    ) AS df3
    ON COALESCE(df.sitetie, df1.sitetie, df2.sitetie) = df3.sitetie
    FULL JOIN
    (
        SELECT pr.sitetie, SUM(om.maintcost) AS friday
        FROM plant_record pr
        JOIN operational_metrics om ON pr.snapkey = om.snapops
        WHERE EXTRACT(DOW FROM pr.snapts) = 5
        GROUP BY pr.sitetie
    ) AS df4
    ON COALESCE(df.sitetie, df1.sitetie, df2.sitetie, df3.sitetie) = df4.sitetie
    FULL JOIN
    (
        SELECT pr.sitetie, SUM(om.maintcost) AS saturday
        FROM plant_record pr
        JOIN operational_metrics om ON pr.snapkey = om.snapops
        WHERE EXTRACT(DOW FROM pr.snapts) = 6
        GROUP BY pr.sitetie
    ) AS df5
    ON COALESCE(df.sitetie, df1.sitetie, df2.sitetie, df3.sitetie, df4.sitetie) = df5.sitetie
    FULL JOIN
    (
        SELECT pr.sitetie, SUM(om.maintcost) AS sunday
        FROM plant_record pr
        JOIN operational_metrics om ON pr.snapkey = om.snapops
        WHERE EXTRACT(DOW FROM pr.snapts) = 0
        GROUP BY pr.sitetie
    ) AS df6
    ON COALESCE(df.sitetie, df1.sitetie, df2.sitetie, df3.sitetie, df4.sitetie, df5.sitetie) = df6.sitetie
