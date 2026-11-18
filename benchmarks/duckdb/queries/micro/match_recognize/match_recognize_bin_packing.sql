SELECT count(*), sum(total), sum(packed) FROM items MATCH_RECOGNIZE(
    PARTITION BY bin ORDER BY i
    MEASURES sum(X.w) AS total, count(X.i) AS packed
    ONE ROW PER MATCH
    PATTERN ((X | {- REST -})+)
    DEFINE X AS sum(X.w) <= 20
);
