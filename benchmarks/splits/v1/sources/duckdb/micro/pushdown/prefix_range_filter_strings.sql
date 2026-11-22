SELECT any_value(probe.v), any_value(build.v)
FROM build, probe
WHERE build.k = probe.k AND p = TRUE;
