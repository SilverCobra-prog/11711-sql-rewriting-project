SELECT slot FROM (SELECT gs.slot FROM generate_series(0, 8) gs(slot) EXCEPT SELECT axiscountval FROM operation) missing ORDER BY slot LIMIT 5;
