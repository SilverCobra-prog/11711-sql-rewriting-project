SELECT count(json_extract(j, '$.user.tags[*]')) FROM docs
