SELECT * FROM integers WHERE i IN (SELECT * FROM other_table) LIMIT 4;
