SELECT snapkey AS ID, snapts AS Timestamp, sitetie AS Value FROM (SELECT *, ROW_NUMBER() OVER (ORDER BY snapts) as rn FROM plant_record) AS ordered ORDER BY rn
