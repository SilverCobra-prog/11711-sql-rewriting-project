SELECT count(*), max(len) FROM hits MATCH_RECOGNIZE(
    PARTITION BY visitor ORDER BY seq
    MEASURES count(*) AS len
    ONE ROW PER MATCH AFTER MATCH SKIP PAST LAST ROW
    PATTERN (A B*)
    DEFINE B AS B.ts - PREV(B.ts) <= 100
);
