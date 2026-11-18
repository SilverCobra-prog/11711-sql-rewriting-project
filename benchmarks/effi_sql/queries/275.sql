WITH plant_stats AS (
  SELECT 
    sitelabel,
    modhook,
    cap_mw,
    MIN(cap_mw) OVER w AS min_cap,
    MAX(cap_mw) OVER w AS max_cap,
    COUNT(*) OVER w AS row_count
  FROM plants
  WINDOW w AS (PARTITION BY sitelabel, modhook)
)
SELECT 
  sitelabel as campaign,
  modhook as supplier,
  cap_mw as plan_quantity,
  CASE 
    WHEN min_cap = max_cap THEN
      CASE WHEN row_count = 1 THEN 'non-relevant' ELSE 'same' END
    ELSE 'different'
  END as Check
FROM plant_stats
ORDER BY 1, 2, 3;
