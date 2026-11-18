select c_custkey from customer where c_nationkey = 2 and c_custkey in (select c_custkey from customer group by c_custkey having count(distinct c_nationkey) = 1);
