SELECT "EquipType" as currency, COUNT(*) as rate 
FROM "Equipment" 
GROUP BY "EquipType" 
ORDER BY rate DESC 
LIMIT 5
