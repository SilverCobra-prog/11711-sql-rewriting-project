WITH ship_modes AS (
  SELECT 
    l_shipmode,
    EXTRACT(MONTH FROM l_shipdate) as ship_month,
    l_extendedprice
  FROM lineitem
)
SELECT 
  l_shipmode as name,
  ship_month as month,
  MAX(l_extendedprice) as month_max,
  MIN(l_extendedprice) as month_min
FROM ship_modes
GROUP BY l_shipmode, ship_month
