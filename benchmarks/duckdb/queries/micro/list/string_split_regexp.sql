SELECT SUM(LENGTH(str_split_regex(l_comment, '[z ]'))) FROM lineitem
