SELECT DISTINCT actoperref as agent_from, SUM(payloadwval) OVER (PARTITION BY actoperref) as from_transaccions FROM actuation_data;
