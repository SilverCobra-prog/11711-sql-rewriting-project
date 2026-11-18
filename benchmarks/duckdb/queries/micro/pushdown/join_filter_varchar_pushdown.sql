select count(*) from t1s t1 join (from t1s where i::bigint % 10e6::bigint = 0) t2 using (i)
