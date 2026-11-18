SELECT currency, rate
FROM (
    SELECT 
        "EquipType" as currency, 
        COUNT(*) as rate,
        RANK() OVER (ORDER BY COUNT(*) DESC) as drnk
    FROM "Equipment" 
    GROUP BY "EquipType"
) ranked
WHERE drnk <= 5
ORDER BY rate DESC
