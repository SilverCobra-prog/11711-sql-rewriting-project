SELECT * FROM customer
ORDER BY
    (c_mktsegment = 'AUTOMOBILE' OR c_mktsegment = 'BUILDING') DESC,
    (c_mktsegment = 'FURNITURE') DESC,
    (c_mktsegment = 'MACHINERY') DESC,
    (c_mktsegment = 'HOUSEHOLD') DESC;
