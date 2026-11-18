SELECT i.* FROM lineitem i JOIN LATERAL (SELECT 1) l ON true;
