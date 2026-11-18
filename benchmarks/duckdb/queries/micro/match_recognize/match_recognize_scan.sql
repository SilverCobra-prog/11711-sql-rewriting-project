SELECT count(*) FROM readings MATCH_RECOGNIZE(
    ORDER BY i
    MEASURES i AS start_i
    ONE ROW PER MATCH
    PATTERN (A B)
    DEFINE A AS v = 0, B AS v = 1
);
