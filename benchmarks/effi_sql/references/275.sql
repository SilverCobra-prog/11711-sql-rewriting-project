SELECT 
  sitelabel as campaign,
  modhook as supplier,
  cap_mw as plan_quantity, 
  CASE WHEN 
      MIN(cap_mw) OVER(PARTITION BY sitelabel, modhook) 
        = MAX(cap_mw) OVER(PARTITION BY sitelabel, modhook) 
    THEN 
        CASE WHEN COUNT(*) OVER(PARTITION BY sitelabel, modhook) = 1 
         THEN 'non-relevant' ELSE 'same' 
        END
    ELSE 'different'
    END as Check
FROM plants
ORDER BY 1, 2, 3;
