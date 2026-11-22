SELECT SUM(build_int_1_0)
FROM "probe"
ASOF JOIN "build"
       ON  "probe"."id" = "build"."id"
      AND "probe"."probe_ts_1_0" >= "build"."build_ts_1_0"
;
