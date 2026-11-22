SELECT max(strlen(lpad(i::VARCHAR, 200, '0'))) FROM range(2000000) t(i)
