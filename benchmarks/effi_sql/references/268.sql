SELECT pr.snapkey as matrix_id,
       (COALESCE(ep.value, 0) + COALESCE(ec.value, 0) + COALESCE(mc.value, 0)) as total_sum
FROM plant_record pr
LEFT JOIN LATERAL (SELECT (elec_perf_snapshot->>'value')::real as value FROM electrical_performance WHERE snaplink = pr.snapkey) ep ON true
LEFT JOIN LATERAL (SELECT (env_snapshot->>'value')::real as value FROM environmental_conditions WHERE snapref = pr.snapkey) ec ON true
LEFT JOIN LATERAL (SELECT (mech_health_snapshot->>'value')::real as value FROM mechanical_condition WHERE snapmk = pr.snapkey) mc ON true
GROUP BY pr.snapkey, ep.value, ec.value, mc.value
