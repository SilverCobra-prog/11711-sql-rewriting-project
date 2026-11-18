SELECT l_comment, (SELECT count(*) FROM unnest(regexp_split_to_array(l_comment, ',')) el WHERE el = '1') as appearances FROM lineitem
