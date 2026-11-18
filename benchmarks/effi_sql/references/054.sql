SELECT l_extendedprice AS original, l_linenumber AS id, l_extendedprice AS revenue, l_discount AS predicted FROM lineitem WHERE l_extendedprice = (SELECT MAX(l_extendedprice) FROM lineitem);
