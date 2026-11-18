SELECT sum(CASE WHEN i%7=0 THEN n
                WHEN i%3=0 THEN NULL
                WHEN i%7=1 THEN n
                ELSE NULL END)
FROM case_values;
