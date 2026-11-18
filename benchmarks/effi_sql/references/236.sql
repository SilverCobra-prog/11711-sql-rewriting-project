SELECT inspectmode as Category, (array_agg(inspectres ORDER BY inspectres))[1] as Details FROM inspection GROUP BY inspectmode;
