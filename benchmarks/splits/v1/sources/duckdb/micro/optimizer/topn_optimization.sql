SELECT * FROM integers WHERE i IN (SELECT * FROM other_table) ORDER BY i LIMIT 4
