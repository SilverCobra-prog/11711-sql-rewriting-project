SELECT
    customer_id,
    date,
    row_number(ORDER BY date::TIMESTAMP ASC) OVER win AS row_by_partition
FROM example
WINDOW win AS (
    PARTITION BY customer_id
    ORDER BY date ASC
    RANGE BETWEEN CURRENT ROW
      AND INTERVAL 1 WEEK FOLLOWING);
