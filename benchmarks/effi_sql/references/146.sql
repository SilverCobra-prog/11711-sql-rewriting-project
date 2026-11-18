SELECT *
        , CASE WHEN l.l_quantity >= 0 THEN l.l_orderkey
               ELSE (
                 SELECT MIN(l2.l_orderkey)
                 FROM lineitem l2
                 WHERE l2.l_orderkey > l.l_orderkey
                   AND l2.l_quantity > 0
               )
          END AS purchaseordernotofulfil
FROM lineitem l;
