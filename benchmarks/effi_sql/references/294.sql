SELECT s.*,
       s.s_acctbal AS score
FROM supplier s
WHERE s.s_nationkey = 1;
