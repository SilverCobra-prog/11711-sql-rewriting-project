SELECT write_log('hello world', scope := 'database', disable_logging := true) from range(0,50000000);
