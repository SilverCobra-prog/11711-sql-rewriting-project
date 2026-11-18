SELECT count(*), sum(n), max(e - s) FROM spans MATCH_RECOGNIZE(
    ORDER BY s, e
    MEASURES first(s) AS s, max(e) AS e, count(*) AS n
    ONE ROW PER MATCH
    PATTERN (J* L)
    DEFINE J AS NEXT(s) <= max(e)
);
