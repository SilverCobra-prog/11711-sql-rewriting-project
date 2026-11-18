WITH distinct_equip_types AS (
    SELECT DISTINCT "EQUIP_CODE", "EquipType"
    FROM "Equipment"
)
SELECT "EQUIP_CODE" as col1, 
       array_agg("EquipType") as col2, 
       cardinality(array_agg("EquipType")) as count 
FROM distinct_equip_types 
GROUP BY "EQUIP_CODE" 
ORDER BY "EQUIP_CODE"
