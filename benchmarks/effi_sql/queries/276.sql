WITH RankedRecords AS (
  SELECT
    sitetie,
    snapts,
    ROW_NUMBER() OVER (PARTITION BY sitetie ORDER BY snapts) AS rn
  FROM
    plant_record
),
ConsecutivePairs AS (
  SELECT
    r1.rn AS from_rank,
    r2.rn AS to_rank,
    r2.snapts - r1.snapts AS days_between
  FROM
    RankedRecords r1
    JOIN RankedRecords r2 ON r1.sitetie = r2.sitetie AND r1.rn + 1 = r2.rn
)
SELECT
  from_rank,
  to_rank,
  AVG(days_between) AS avg_days_between_borrowings
FROM
  ConsecutivePairs
GROUP BY
  from_rank,
  to_rank
ORDER BY
  from_rank,
  to_rank;
