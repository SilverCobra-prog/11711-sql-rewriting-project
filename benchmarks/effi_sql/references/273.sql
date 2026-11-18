WITH RECURSIVE location_hierarchy AS (
  SELECT 
    r.botcode as id,
    r.botcode as name,
    r.botcode as path,
    1 as level
  FROM robot_record r
  WHERE EXISTS (
    SELECT 1 
    FROM operation o 
    WHERE o.operrecref = r.botcode 
    AND o.operrecref IS NOT NULL
  )
  
  UNION ALL
  
  SELECT 
    r.botcode as id,
    r.botcode as name,
    lh.path || '>' || r.botcode as path,
    lh.level + 1 as level
  FROM location_hierarchy lh
  JOIN operation o ON o.operreg = lh.name
  JOIN robot_record r ON r.botcode = o.operrecref
)
SELECT id, name, path, level FROM location_hierarchy ORDER BY path;
