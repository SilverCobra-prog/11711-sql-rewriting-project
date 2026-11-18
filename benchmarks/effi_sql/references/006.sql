WITH first_week_val AS (
  SELECT min(date_trunc('week', o_orderdate)) as fw
  FROM orders
),
orders_with_biweek AS (
  SELECT orders.*,
         fw.fw as first_week
  FROM orders
  CROSS JOIN first_week_val fw
)
SELECT orders.*,
       (first_week + floor(extract(epoch from o_orderdate::timestamp - first_week) / (14 * 86400)) * 14 * interval '1 day')::date as biweek
FROM orders_with_biweek orders;
