SELECT count(*) FROM readings MATCH_RECOGNIZE(
    ORDER BY i
    MEASURES i AS start_i
    ALL ROWS PER MATCH
    PATTERN (A+ B+ A+)
    DEFINE A AS v < 12, B AS v >= 12
);
