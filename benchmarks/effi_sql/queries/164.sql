SELECT p.*, COUNT(*) OVER (PARTITION BY p_name) AS name_count FROM part p;
