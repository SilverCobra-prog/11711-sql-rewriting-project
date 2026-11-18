SELECT "OPER_status" as status, sum("MAINT_COST_usd") as sum_amount, "LAST_maint_date" as transaction_date FROM "OperationMaintenance" GROUP BY "OPER_status", "LAST_maint_date"
