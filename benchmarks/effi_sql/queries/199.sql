SELECT 
    l_orderkey as docid, 
    'C:\documents\' || l_orderkey || '_' || l_linenumber::VARCHAR || '.' || l_shipinstruct AS FilePath 
FROM lineitem 
WHERE l_shipinstruct = 'DELIVER IN PERSON'

UNION ALL

SELECT 
    l_orderkey as docid, 
    'C:\documents\' || l_orderkey || '.' || l_shipinstruct AS FilePath 
FROM lineitem 
WHERE l_shipinstruct != 'DELIVER IN PERSON'
