SELECT SUM(v)
FROM probe ASOF JOIN build USING(k, t);
