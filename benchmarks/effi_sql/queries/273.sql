WITH RECURSIVE location_hierarchy AS (
  SELECT 
    r.botcode as id,
    r.botcode as name,
    r.botcode as path,
    1 as level
  FROM robot_record r
  WHERE r.botcode IN (SELECT DISTINCT o.operrecref FROM operation o WHERE o.operrecref IS NOT NULL)
  
  UNION ALL
  
  SELECT 
    r.botcode as id,
    r.botcode as name,
    lh.path || '>' || r.botcode as path,
    lh.level + 1 as level
  FROM robot_record r
  JOIN operation o ON r.botcode = o.operrecref
  JOIN location_hierarchy lh ON o.operreg = lh.name
)
SELECT * FROM location_hierarchy ORDER BY path;
