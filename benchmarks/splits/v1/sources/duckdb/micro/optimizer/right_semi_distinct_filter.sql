SELECT count(*) FROM probe WHERE k IN (SELECT DISTINCT k FROM build);
