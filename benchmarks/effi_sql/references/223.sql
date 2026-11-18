SELECT c_name AS name, string_agg(
  CASE length(TRIM(match_result))
    WHEN 0 THEN lower(c_comment)
    ELSE match_result
  END, '. '
) AS final_doc 
FROM customer
LEFT JOIN LATERAL (
  SELECT (regexp_match(lower(c_comment), 'process\s+explanation\s*:\s*(.*?)(\.\s*final activity|$)', 'i'))[1] AS match_result
) AS regex_match ON true
GROUP BY c_name
