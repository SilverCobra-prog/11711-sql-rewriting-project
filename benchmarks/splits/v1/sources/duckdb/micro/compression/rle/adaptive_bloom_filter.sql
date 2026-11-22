SELECT count(*) FROM probe p JOIN build b ON p.k=b.k WHERE b.keep;
