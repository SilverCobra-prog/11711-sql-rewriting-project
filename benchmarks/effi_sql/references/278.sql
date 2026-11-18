SELECT period, value
FROM (VALUES 
    (DATE '2020-01-01', 1),
    (DATE '2020-01-02', 2),
    (DATE '2020-01-03', 3),
    (DATE '2020-01-04', 4),
    (DATE '2020-01-05', 5),
    (DATE '2020-01-06', 0),
    (DATE '2020-01-07', 6),
    (DATE '2020-01-08', 7),
    (DATE '2020-01-09', 8),
    (DATE '2020-01-10', 9)
) AS PERIODS(period, value)
