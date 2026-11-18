SELECT DISTINCT
  l_shipmode as name,
  EXTRACT(MONTH FROM l_shipdate) as month,
  MAX(l_extendedprice) OVER (PARTITION BY l_shipmode, EXTRACT(MONTH FROM l_shipdate)) as month_max,
  MIN(l_extendedprice) OVER (PARTITION BY l_shipmode, EXTRACT(MONTH FROM l_shipdate)) as month_min
FROM lineitem
