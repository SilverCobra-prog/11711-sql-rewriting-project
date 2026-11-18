SELECT customer, product
FROM (
    SELECT 
        mfgnameval AS customer, 
        modelseriesval AS product,
        ROW_NUMBER() OVER (ORDER BY mfgnameval, modelseriesval) as rn
    FROM robot_details
) AS ordered_data
ORDER BY rn;
