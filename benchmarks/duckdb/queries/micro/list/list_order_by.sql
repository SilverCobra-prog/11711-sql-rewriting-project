select sum(length(l)) FROM (
	select a, b, list(c order by c) l
	from issue5920 
	group by 1, 2
	) t;
