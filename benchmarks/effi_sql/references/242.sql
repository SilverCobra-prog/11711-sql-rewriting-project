WITH filtered_plants AS (SELECT cap_mw FROM plants WHERE cap_mw IS NOT NULL) SELECT cap_mw AS col_name, COUNT(*) AS count FROM filtered_plants GROUP BY cap_mw
