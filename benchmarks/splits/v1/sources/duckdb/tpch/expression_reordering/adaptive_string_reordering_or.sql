SELECT COUNT(*) FROM lineitem WHERE l_comment LIKE '%_%' OR l_comment LIKE '%s%' OR l_comment LIKE '%str%';
