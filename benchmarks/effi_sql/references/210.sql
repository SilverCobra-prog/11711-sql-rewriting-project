SELECT li.* FROM lineitem li JOIN part p ON p.p_partkey = li.l_partkey WHERE p.p_partkey IN (1, 2) AND li.l_linenumber = (SELECT MIN(l_linenumber) FROM lineitem WHERE l_partkey = p.p_partkey)
