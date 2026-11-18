SELECT write_log('hello world', disable_logging := true, level := 'warning', scope := 'database', log_type := 'duckdb.SomeName.SomeOtherName.BlaBla' ) from range(0,10000000);
