SELECT actoperref as agent_from, SUM(payloadwval) as from_transaccions FROM actuation_data GROUP BY actoperref;
