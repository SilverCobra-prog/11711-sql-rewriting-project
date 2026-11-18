SELECT jperfid, array_agg(jperfoperref) OVER (PARTITION BY jperfid ORDER BY jperfoperref) FROM joint_performance;
