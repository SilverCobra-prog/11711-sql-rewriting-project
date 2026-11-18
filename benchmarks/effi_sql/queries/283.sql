SELECT 
    j.date,
    j.product_id,
    j.qty_in,
    j.qty_out
FROM "OperationMaintenance" om
JOIN "Equipment" e ON om."equipRef" = e."EQUIP_CODE"
CROSS JOIN LATERAL (
    VALUES 
    (om."LAST_maint_date", e."EQUIP_CODE", om."OPER_hours", NULL),
    (om."LAST_maint_date", e."EQUIP_CODE", NULL, om."MAINT_COST_usd")
) j(date, product_id, qty_in, qty_out)
