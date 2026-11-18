SELECT op.* FROM plant_record pr INNER JOIN operational_metrics op ON pr.snapkey = op.snapops WHERE COALESCE(op.revloss, '') NOT IN ('DELETE');
