WITH customer_products AS (
    SELECT mfgnameval AS customer, modelseriesval AS product 
    FROM robot_details
)
SELECT customer, product FROM customer_products ORDER BY customer, product;
