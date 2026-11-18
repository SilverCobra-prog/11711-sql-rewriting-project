SELECT d.*, unnested_tag.tag_value AS tag FROM lineitem d CROSS JOIN LATERAL (SELECT unnest(string_to_array(trim(both '[]' from (d.l_comment)), ',')) AS tag_value) AS unnested_tag;
