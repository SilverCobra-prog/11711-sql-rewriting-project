SELECT L_ORDERKEY as survey_id, MIN(L_QUANTITY) OVER() as sonda, L_SHIPDATE as data_cria, L_RETURNFLAG as answer FROM LINEITEM;
