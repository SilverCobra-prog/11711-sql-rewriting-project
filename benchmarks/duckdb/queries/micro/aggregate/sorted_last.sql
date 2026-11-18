SELECT time::DATE, id, last(value ORDER BY time ASC)
FROM df
GROUP BY ALL
