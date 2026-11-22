SELECT
    MIN(s['year'])
    , MIN(s['month'])
FROM (
    SELECT DATE_PART(['year', 'month'], d) AS s
    FROM dates) tbl(s);
