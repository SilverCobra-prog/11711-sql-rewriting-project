SELECT write_log('hello world', scope := 'connection') from range(0,50000000);
