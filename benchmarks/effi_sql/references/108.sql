select l_comment, 
  ( select count(*)
    from unnest(string_to_array(l_comment, ',')) el
    where el = '1'
  ) as appearances
from lineitem
