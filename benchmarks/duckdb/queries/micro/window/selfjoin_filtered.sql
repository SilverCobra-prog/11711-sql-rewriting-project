FROM services 
QUALIFY count(*) OVER(PARTITION BY "Service:Date", "Service:Train number") = 1
