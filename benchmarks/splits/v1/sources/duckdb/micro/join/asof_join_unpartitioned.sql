SELECT SUM(v)
FROM "events"
ASOF JOIN "vals"
USING (ts)
;
