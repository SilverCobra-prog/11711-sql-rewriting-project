SELECT count(*) FROM run MATCH_RECOGNIZE(
    ORDER BY i
    MEASURES count(*) AS len
    ONE ROW PER MATCH
    PATTERN ((A+)+ B)
    DEFINE A AS A.c = 'a', B AS B.c = 'b'
);
