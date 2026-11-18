SELECT snapkey, RowNum FROM (SELECT snapkey, ROW_NUMBER() OVER (ORDER BY snapts) AS RowNum FROM plant_record) sub
