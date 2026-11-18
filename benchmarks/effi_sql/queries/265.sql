SELECT recreg as entry_id, botcode as entry_name FROM robot_record WHERE recreg NOT IN (SELECT DISTINCT mechactref FROM mechanical_status WHERE mechoperref NOT IN ('OP001', 'OP002', 'OP003'))
