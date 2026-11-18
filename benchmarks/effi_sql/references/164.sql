SELECT p.*, c.name_count FROM part p JOIN (SELECT p_name, COUNT(*) AS name_count FROM part GROUP BY p_name) c ON p.p_name = c.p_name;
