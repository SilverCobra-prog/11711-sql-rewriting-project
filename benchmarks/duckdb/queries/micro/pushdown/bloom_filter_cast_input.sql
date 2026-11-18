SELECT count(*) FROM probe p JOIN build b ON CAST(p.k AS INTEGER)=b.k;
