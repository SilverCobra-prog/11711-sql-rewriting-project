SELECT o.*
FROM orders o
WHERE o.o_clerk <> ' '
  AND EXISTS (
    SELECT 1
    FROM (VALUES ('F'::char(1)), ('O'::char(1))) AS v(status)
    WHERE v.status = o.o_orderstatus
  );
