WITH excluded_ops AS (SELECT operreg FROM operation WHERE apptypeval = 'xxxx') SELECT o1.* FROM operation o1 LEFT JOIN excluded_ops e ON o1.operreg = e.operreg WHERE e.operreg IS NULL
