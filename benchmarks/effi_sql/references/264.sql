WITH filtered_faults AS (SELECT 1 FROM maintenance_and_fault WHERE faultpredscore IS NOT NULL) SELECT count(*) FROM filtered_faults
