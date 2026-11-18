SELECT p_type,
       SUM((p_container = 'SM CASE')::int) AS not_submitted,
       SUM((p_container = 'SM BOX')::int) AS partnered,
       SUM((p_container = 'MED BOX')::int) AS pending,
       SUM((p_container = 'LG CASE')::int) AS suspended,
       SUM((p_container = 'JUMBO PKG')::int) AS rejected
FROM part
GROUP BY p_type;
