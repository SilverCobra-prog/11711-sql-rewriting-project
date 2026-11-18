SELECT jperfid, array_agg(jperfoperref ORDER BY jperfoperref) FROM joint_performance GROUP BY jperfid;
