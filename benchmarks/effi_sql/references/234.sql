SELECT gs.slot
FROM generate_series(0, 8) gs(slot)
WHERE NOT EXISTS (
    SELECT 1
    FROM operation o
    WHERE o.axiscountval = gs.slot
)
ORDER BY gs.slot
LIMIT 5;
