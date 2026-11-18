SELECT
  from_rank,
  to_rank,
  AVG(next_borrowing_date - current_borrowing_date) AS avg_days_between_borrowings
FROM (
  SELECT
    name,
    borrowing_rank AS from_rank,
    LEAD(borrowing_rank) OVER (PARTITION BY name ORDER BY date_library_book_borrowed) AS to_rank,
    date_library_book_borrowed AS current_borrowing_date,
    LEAD(date_library_book_borrowed) OVER (PARTITION BY name ORDER BY date_library_book_borrowed) AS next_borrowing_date
  FROM (
    SELECT
      sitetie AS name,
      snapts AS date_library_book_borrowed,
      ROW_NUMBER() OVER (PARTITION BY sitetie ORDER BY snapts) AS borrowing_rank
    FROM
      plant_record
  ) AS RankedBorrowings
) AS BorrowingPairs
WHERE
  next_borrowing_date IS NOT NULL
GROUP BY
  from_rank,
  to_rank
ORDER BY
  from_rank,
  to_rank;
