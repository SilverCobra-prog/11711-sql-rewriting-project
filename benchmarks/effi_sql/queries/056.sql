SELECT array_to_string(REGEXP_MATCHES(REPLACE(p_name, ' ', '.'), '(?:[^.]+\.){3}([^.]+)(?:\.|$)'), '') AS col1 FROM part
