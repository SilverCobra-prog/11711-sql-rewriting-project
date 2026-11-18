SELECT write_log('hello world', level := 'warning', scope := 'database', log_type := 'duckdb.SomeName.SomeOtherName.BlaBla' ) from range(0,1000000);
