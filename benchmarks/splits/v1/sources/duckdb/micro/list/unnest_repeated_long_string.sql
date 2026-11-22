SELECT count(*), sum(length(s)) FROM (SELECT s, unnest(range(65536)) FROM t);
