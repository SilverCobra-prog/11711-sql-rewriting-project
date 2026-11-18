SELECT count(json_transform(j, '{"id":"BIGINT","user":{"name":"VARCHAR","tags":"BIGINT[]"},"ts":"BIGINT"}')) FROM docs
