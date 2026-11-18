WITH maintenance_agg AS (
    SELECT "OPER_status", "LAST_maint_date", sum("MAINT_COST_usd") as total_cost
    FROM "OperationMaintenance"
    GROUP BY "OPER_status", "LAST_maint_date"
)
SELECT "OPER_status" as status, total_cost as sum_amount, "LAST_maint_date" as transaction_date
FROM maintenance_agg
