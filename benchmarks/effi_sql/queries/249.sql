SELECT DISTINCT botcode, COUNT(botcode) OVER (PARTITION BY botcode) as name_count FROM robot_record;
