SELECT "EQUIP_CODE" as col1, array_agg(DISTINCT "EquipType") as col2, cardinality(array_agg(DISTINCT "EquipType")) as count FROM "Equipment" GROUP BY "EQUIP_CODE" ORDER BY "EQUIP_CODE"
