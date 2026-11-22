SELECT count(*) FROM run MATCH_RECOGNIZE(
    ORDER BY i
    MEASURES count(*) AS len
    ONE ROW PER MATCH
    PATTERN ((A{0,1}){4000} A{4000})
    DEFINE A AS A.c = 'a'
);
