SELECT count(*) FROM (SELECT 1 FROM lineitem n, LATERAL (SELECT SUBSTR(n.l_quantity::text, 1, 1) AS first_char) s WHERE s.first_char BETWEEN '0' AND '9') AS sub;
