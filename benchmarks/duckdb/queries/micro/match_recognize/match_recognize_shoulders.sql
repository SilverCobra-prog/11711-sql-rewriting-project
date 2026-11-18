SELECT count(*), sum(len) FROM ticks MATCH_RECOGNIZE(
    ORDER BY i
    MEASURES last(i) - first(i) + 1 AS len
    ONE ROW PER MATCH AFTER MATCH SKIP PAST LAST ROW
    PATTERN (S UP+ DOWN+ UP2+ DOWN+ UP+ DOWN2+)
    DEFINE UP AS v > PREV(v), DOWN AS v < PREV(v), UP2 AS v > max(UP.v), DOWN2 AS v < min(DOWN.v)
);
