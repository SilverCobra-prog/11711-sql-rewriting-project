select c_custkey from (select c_custkey, min(c_nationkey) as min_nation, max(c_nationkey) as max_nation from customer group by c_custkey) sub where min_nation = 2 and max_nation = 2;
