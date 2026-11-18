WITH filtered_counts AS (
    SELECT 
        l_orderkey, 
        l_partkey, 
        l_suppkey, 
        l_linenumber,
        COUNT(*) as count
    FROM lineitem
    WHERE l_shipdate BETWEEN '1992-01-02' AND '1998-12-01'
      AND l_commitdate BETWEEN '1992-01-31' AND '1998-10-31'
    GROUP BY l_orderkey, l_partkey, l_suppkey, l_linenumber
)
SELECT
    encode(sha256(CONCAT(l_orderkey::text, l_partkey::text, l_suppkey::text, l_linenumber::text)::bytea), 'hex') as hash,
    l_orderkey as field1,
    l_partkey as field2,
    l_suppkey as field3,
    l_linenumber as field4,
    count
FROM filtered_counts;
