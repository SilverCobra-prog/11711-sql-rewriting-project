SELECT l_returnflag, COUNT(*) AS count FROM lineitem GROUP BY l_returnflag ORDER BY l_returnflag LIMIT (SELECT COUNT(DISTINCT l_returnflag) FROM lineitem);
