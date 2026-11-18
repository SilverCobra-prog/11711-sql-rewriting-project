SELECT lhs.l_orderkey as l, rhs.l_orderkey as r
FROM lineitem lhs 
INNER JOIN lineitem rhs
        ON lhs.l_orderkey < rhs.l_orderkey
WHERE rhs.l_orderkey < (rhs.l_suppkey // 100);
