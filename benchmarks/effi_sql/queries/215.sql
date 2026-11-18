SELECT *, MAX(l_shipdate) OVER () AS date_max FROM lineitem
