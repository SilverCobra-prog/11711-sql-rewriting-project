SELECT a from (SELECT STRUCT_PACK(a := (SELECT LIST(len + j) FROM stage), b := j)
as a FROM range(5000) tbl2(j)) as t;
