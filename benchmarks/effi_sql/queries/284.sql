WITH CTE AS (
  SELECT
    TO_CHAR(rects, 'YYYY-MM') AS Year_Month,
    EXTRACT(YEAR FROM rects) AS Year,
    EXTRACT(MONTH FROM rects) AS Month,
    COUNT(DISTINCT botcode) AS Headcount
  FROM robot_record
  GROUP BY TO_CHAR(rects, 'YYYY-MM'), EXTRACT(YEAR FROM rects), EXTRACT(MONTH FROM rects)
),
YearStartingHeadcount AS (
  SELECT
    0 AS NumVolTerms,
    Month,
    Year,
    Headcount,
    CASE
      WHEN Month = 1 THEN LAG(Headcount, 1) OVER (ORDER BY Year, Month)
      WHEN Year = 2022 THEN NULL
      ELSE 1548
    END AS StartingYearHeadcount
  FROM CTE
)
SELECT * FROM YearStartingHeadcount;
