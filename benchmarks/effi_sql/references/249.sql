SELECT botcode, COUNT(botcode) as name_count FROM robot_record WHERE botcode IS NOT NULL GROUP BY botcode HAVING COUNT(botcode) >= 1;
