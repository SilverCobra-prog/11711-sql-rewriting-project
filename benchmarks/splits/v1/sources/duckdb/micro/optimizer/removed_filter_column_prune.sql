SELECT grp, count(*) FROM events WHERE uuid IS NOT NULL GROUP BY grp ORDER BY grp;
