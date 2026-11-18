SELECT t1.l_orderkey, t1.l_shipmode,
       CASE 
         WHEN EXISTS (
           SELECT 1 
           FROM lineitem t2 
           WHERE t2.l_orderkey = t1.l_orderkey AND t2.l_shipmode = t1.l_shipmode AND t2.l_shipdate < t1.l_shipdate 
         ) THEN 1 
         ELSE 0 
       END travelled
FROM lineitem t1;
