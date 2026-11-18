WITH supply_costs AS (SELECT ps_supplycost FROM partsupp) SELECT ps_supplycost + 10 AS cust_price FROM supply_costs
