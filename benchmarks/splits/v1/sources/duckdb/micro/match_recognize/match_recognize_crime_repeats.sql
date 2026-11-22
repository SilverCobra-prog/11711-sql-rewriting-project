SELECT count(*) FROM crimes MATCH_RECOGNIZE(
    ORDER BY datetime
    MEASURES count(*) AS n
    ONE ROW PER MATCH
    AFTER MATCH SKIP TO NEXT ROW
    PATTERN (A (B+ C)+ D)
    DEFINE A AS A.primary_type = 'THEFT', B AS B.primary_type = 'BATTERY',
           C AS C.primary_type = 'NARCOTICS', D AS D.primary_type = 'ASSAULT'
);
