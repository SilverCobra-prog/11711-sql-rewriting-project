SELECT count(*) FROM quotes MATCH_RECOGNIZE(
    PARTITION BY isin ORDER BY time
    MEASURES count(*) AS len
    ONE ROW PER MATCH AFTER MATCH SKIP TO LAST FIN
    PATTERN (STRT D1 D2 DOWN+ UP+ U1 U2 FIN)
    DEFINE D1 AS D1.price < PREV(D1.price), D2 AS D2.price < PREV(D2.price),
           DOWN AS DOWN.price < PREV(DOWN.price), UP AS UP.price > PREV(UP.price),
           U1 AS U1.price > PREV(U1.price), U2 AS U2.price > PREV(U2.price),
           FIN AS D1.price < FIN.price
);
