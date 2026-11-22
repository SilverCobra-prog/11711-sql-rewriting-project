select sum(length(s)) FROM (
	select a, b, string_agg(c, ',' order by c) s
	from issue5920 
	group by 1, 2
	) t;
