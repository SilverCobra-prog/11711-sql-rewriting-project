SELECT sum(a+s) FROM (SELECT avg(x) AS a,stddev_samp(x) AS s FROM avg_stddev GROUP BY g);
