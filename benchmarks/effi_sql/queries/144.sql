SELECT SUM(o.o_totalprice * (c.c_mktsegment = 'BUILDING')::int) AS Men, SUM(o.o_totalprice * (c.c_mktsegment = 'MACHINERY')::int) AS Women FROM customer c JOIN orders o ON c.c_custkey = o.o_custkey
