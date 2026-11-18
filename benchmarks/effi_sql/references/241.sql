WITH all_data AS (
    SELECT actrecref, payloadwval
    FROM actuation_data 
)
SELECT actrecref, sum(payloadwval)
FROM all_data 
GROUP BY actrecref 
HAVING sum(payloadwval) > 10;
