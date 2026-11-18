WITH filtered_lineitem AS (
  SELECT l_shipdate 
  FROM lineitem 
  WHERE l_shipdate >= '1998-04-01' AND l_shipdate <= '1998-04-30'
)
SELECT rank() over(PARTITION BY CASE WHEN EXTRACT(DOW FROM l_shipdate) = 6 THEN 1 ELSE 0 END) AS "week", EXTRACT(DOW FROM l_shipdate) AS dayy, to_char(l_shipdate, 'TMDay') AS dayname, l_shipdate AS tanggal FROM filtered_lineitem GROUP BY dayy, tanggal ORDER BY tanggal ASC
