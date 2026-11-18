SELECT 
  robot_details.modelseriesval as name,
  SUM(operation.totopshrval) as commission
FROM operation
LEFT JOIN robot_details
ON robot_details.botdetreg = operation.operrecref
GROUP BY 1
