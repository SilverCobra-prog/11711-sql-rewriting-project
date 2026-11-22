SELECT 
	l_orderkey, 
	l_shipdate, 
	l_linenumber, 
	mode(l_linenumber ORDER BY l_linenumber DESC) over w AS l_mode,
FROM lineitem
WINDOW w AS (
    order by l_orderkey, l_shipdate 
        rows between mod(rowid * 47, 521) preceding and GREATEST(400 - mod(rowid * 47, 521), 0) following
)
QUALIFY l_mode > 1
ORDER BY ALL
;
