select sum(l_extendedprice * least(extract(epoch from (current_timestamp - l_shipdate)) / 60.0, 30.0) / 30.0) as t from lineitem where l_shipdate <= current_timestamp;
