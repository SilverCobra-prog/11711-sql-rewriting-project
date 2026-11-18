SELECT l_orderkey AS id,
       MAX(l_comment) FILTER (WHERE TRIM(l_shipinstruct) = 'DELIVER IN PERSON') AS are_you_male,
       MAX(l_comment) FILTER (WHERE TRIM(l_shipinstruct) = 'TAKE BACK RETURN') AS hair_color,
       MAX(l_comment) FILTER (WHERE TRIM(l_shipinstruct) = 'NONE') AS eye_color
FROM lineitem
GROUP BY l_orderkey;
