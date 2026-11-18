SELECT count(*) FROM runs MATCH_RECOGNIZE(
    ORDER BY seq
    MEASURES count(*) AS steps
    ONE ROW PER MATCH
    PATTERN (BROWSE+ SELECT_IT+ CHECKOUT+ REFUND)
    DEFINE BROWSE AS BROWSE.action = 'browse', SELECT_IT AS SELECT_IT.action = 'select',
           CHECKOUT AS CHECKOUT.action = 'checkout', REFUND AS REFUND.action = 'refund'
);
