SELECT COUNT(*) FILTER (WHERE faultpredscore IS NOT NULL) OVER () FROM maintenance_and_fault LIMIT 1
