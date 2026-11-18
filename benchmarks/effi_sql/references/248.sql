SELECT e."EQUIP_CODE" as id, om."OPER_status" as columnA FROM "Equipment" e INNER JOIN "OperationMaintenance" om ON om."equipRef" = e."EQUIP_CODE";
