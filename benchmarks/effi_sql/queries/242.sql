SELECT DISTINCT cap_mw AS col_name, COUNT(cap_mw) OVER(PARTITION BY cap_mw) AS count FROM plants WHERE cap_mw IS NOT NULL
