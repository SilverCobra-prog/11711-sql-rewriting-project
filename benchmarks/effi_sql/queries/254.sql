SELECT case_number, name, date_entered FROM (SELECT snapkey as case_number, sitetie as name, snapts as date_entered, ROW_NUMBER() OVER (ORDER BY snapts) as rn FROM plant_record) sub ORDER BY rn
