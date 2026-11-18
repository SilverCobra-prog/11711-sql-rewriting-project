SELECT count(*), sum(id) FROM j, LATERAL json_each(j.doc);
