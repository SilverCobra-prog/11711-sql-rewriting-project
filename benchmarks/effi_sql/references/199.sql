WITH processed_lineitem AS (
    SELECT 
        l_orderkey,
        l_shipinstruct,
        l_linenumber,
        CASE 
            WHEN l_shipinstruct = 'DELIVER IN PERSON' 
            THEN '_' || CAST(l_linenumber AS VARCHAR) 
            ELSE '' 
        END AS linenumber_suffix
    FROM lineitem
)
SELECT 
    l_orderkey as docid, 
    'C:\documents\' || l_orderkey || linenumber_suffix || '.' || l_shipinstruct AS FilePath 
FROM processed_lineitem
