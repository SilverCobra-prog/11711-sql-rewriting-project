SELECT l_orderkey as id,
  case 
    when l_returnflag = 'A' then 'First'     
    when l_returnflag = 'N' then 'Second' 
    when l_returnflag = 'R' then 'Third' 
  end as category_indicator,
  l_returnflag as category_data
FROM lineitem as t;
