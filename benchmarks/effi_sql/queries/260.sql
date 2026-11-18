SELECT COUNT(*) FILTER (WHERE sitetie = 'Bob' AND DATE(snapts) = CURRENT_DATE) AS count_called_bob FROM plant_record
