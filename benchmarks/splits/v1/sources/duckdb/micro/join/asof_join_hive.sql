SELECT t.sym, t.time, t.price, t.size, t.stop, t.cond, t.ex
FROM (
    SELECT sym, time, price, size, stop, cond, ex, tid
    FROM trade
    WHERE time BETWEEN getvariable('datadate') + INTERVAL '16 hours 20 minutes'
                   AND getvariable('datadate') + INTERVAL '16 hours 30 minutes'
) t
ASOF LEFT JOIN (
    SELECT sym, time, bid, ask, bsize, asize, cond
    FROM quote
) q USING (sym, time)
ORDER BY tid;
