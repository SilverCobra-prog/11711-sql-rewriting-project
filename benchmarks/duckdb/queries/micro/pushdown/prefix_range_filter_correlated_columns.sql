SELECT any_value(probe.v1), any_value(probe.v2), any_value(build.v1), any_value(build.v2) FROM build, probe WHERE build.id = probe.bid AND p = TRUE;
