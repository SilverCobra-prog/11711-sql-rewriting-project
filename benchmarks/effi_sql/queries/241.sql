WITH materialized_data AS MATERIALIZED (
    SELECT actrecref, payloadwval
    FROM actuation_data 
)
SELECT actrecref, sum(payloadwval)
FROM materialized_data 
GROUP BY actrecref 
HAVING sum(payloadwval) > 10;
