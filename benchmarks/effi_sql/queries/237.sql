SELECT COUNT(Reg) as Reg FROM (
    SELECT COUNT(*) AS Reg
    FROM (
        SELECT pr.sitetie, COUNT(*) OVER (PARTITION BY pr.sitetie) as cnt
        FROM plant_record pr 
        JOIN plants p ON pr.sitetie = p.sitekey 
        JOIN operational_metrics om ON pr.snapkey = om.snapops 
        JOIN alert a ON pr.snapkey = a.snapalrt 
        WHERE p.docstate IN ('1','5','7') 
        AND p.sitekey NOT IN ('7','13') 
        AND p.goliveon IS NULL 
        AND pr.snapts BETWEEN (CURRENT_DATE - INTERVAL '21 days') AND (CURRENT_DATE - INTERVAL '7 days')
    ) sub
    WHERE cnt > 1
    GROUP BY sitetie
) z;
