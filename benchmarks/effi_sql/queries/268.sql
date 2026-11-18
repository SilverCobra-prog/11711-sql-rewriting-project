SELECT pr.snapkey as matrix_id, 
       (COALESCE((ep.elec_perf_snapshot->>'value')::real, 0) + 
        COALESCE((ec.env_snapshot->>'value')::real, 0) + 
        COALESCE((mc.mech_health_snapshot->>'value')::real, 0)) as total_sum
FROM plant_record pr
LEFT JOIN electrical_performance ep ON pr.snapkey = ep.snaplink
LEFT JOIN environmental_conditions ec ON pr.snapkey = ec.snapref
LEFT JOIN mechanical_condition mc ON pr.snapkey = mc.snapmk
GROUP BY pr.snapkey, ep.elec_perf_snapshot, ec.env_snapshot, mc.mech_health_snapshot;
