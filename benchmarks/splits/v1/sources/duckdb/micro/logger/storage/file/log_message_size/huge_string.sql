SELECT write_log(repeat('hellohello', 1000), level := 'info', scope := 'connection' ) from range(0,7000);
