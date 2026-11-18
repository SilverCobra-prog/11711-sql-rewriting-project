select ids.id,
       (select max(l_comment) from lineitem where l_orderkey = ids.id and trim(l_shipinstruct) = 'DELIVER IN PERSON') as are_you_male,
       (select max(l_comment) from lineitem where l_orderkey = ids.id and trim(l_shipinstruct) = 'TAKE BACK RETURN') as hair_color,
       (select max(l_comment) from lineitem where l_orderkey = ids.id and trim(l_shipinstruct) = 'NONE') as eye_color
from (select distinct l_orderkey as id from lineitem) ids;
