SELECT p_partkey as obj_key,
       MAX(p_size) as updated_on,
       MAX('A'::char(1)) as status,
       COALESCE(MAX(CASE WHEN dataset = 1 THEN p_size::text END), (SELECT default_value FROM (VALUES (1, '1990-01-01')) AS types(type_key, default_value) WHERE type_key = 1)) as "DOB",
       COALESCE(MAX(CASE WHEN dataset = 2 THEN p_name END), (SELECT default_value FROM (VALUES (2, 'Unknown')) AS types(type_key, default_value) WHERE type_key = 2)) as "First Name",
       COALESCE(MAX(CASE WHEN dataset = 3 THEN p_brand END), (SELECT default_value FROM (VALUES (3, 'Unknown')) AS types(type_key, default_value) WHERE type_key = 3)) as "Last Name",
       COALESCE(MAX(CASE WHEN dataset = 4 THEN p_retailprice::text END), (SELECT default_value FROM (VALUES (4, '0')) AS types(type_key, default_value) WHERE type_key = 4)) as "Contact"
FROM (
    SELECT p.*, 1 as dataset FROM part p
    UNION ALL
    SELECT p.*, 2 as dataset FROM part p
    UNION ALL
    SELECT p.*, 3 as dataset FROM part p
    UNION ALL
    SELECT p.*, 4 as dataset FROM part p
) AS expanded_parts
GROUP BY p_partkey
