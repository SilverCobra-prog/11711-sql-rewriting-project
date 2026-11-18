SELECT op.*
FROM (SELECT DISTINCT pr.snapkey FROM plant_record pr) AS distinct_ids
INNER JOIN operational_metrics op ON distinct_ids.snapkey = op.snapops
WHERE op.revloss NOT IN ('DELETE');
