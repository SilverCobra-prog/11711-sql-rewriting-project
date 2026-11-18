WITH region_filter AS (
    SELECT r_regionkey FROM region WHERE r_name = 'EUROPE'
),
nation_filter AS (
    SELECT n_nationkey, n_name FROM nation WHERE n_regionkey IN (SELECT r_regionkey FROM region_filter)
),
customer_filter AS (
    SELECT c_custkey, n_name FROM customer JOIN nation_filter ON c_nationkey = n_nationkey
),
orders_filter AS (
    SELECT o_orderkey, n_name FROM orders JOIN customer_filter ON o_custkey = c_custkey
),
lineitem_part AS (
    SELECT l_orderkey, p_type FROM lineitem JOIN part ON p_partkey = l_partkey
),
final_data AS (
    SELECT 
       n_name as country, 
       p_type as item_cat
    FROM orders_filter of
    JOIN lineitem_part lp ON lp.l_orderkey = of.o_orderkey
)
SELECT 
   country, 
   item_cat, 
   COUNT(*) as cat_sales,
   COUNT(*) OVER () as total_sales,
   COUNT(*)::decimal / COUNT(*) OVER () as share
FROM final_data
GROUP BY country, item_cat
