SELECT count(*), sum(p.k) FROM probe p JOIN build b ON p.k=b.k WHERE b.keep AND p.g<3;
