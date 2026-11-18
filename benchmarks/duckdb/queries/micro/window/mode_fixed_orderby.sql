SELECT 
	l_orderkey, 
	l_shipdate, 
	l_linenumber, 
	mode(l_linenumber ORDER BY l_linenumber DESC) over w AS l_mode,
FROM lineitem
WINDOW w AS (
    order by l_orderkey, l_shipdate 
        rows between 175 preceding and 175 following
)
QUALIFY l_mode > 1
ORDER BY ALL
;
