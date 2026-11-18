SELECT DISTINCT inspectmode as Category, FIRST_VALUE(inspectres) OVER (PARTITION BY inspectmode ORDER BY inspectres) as Details FROM inspection;
