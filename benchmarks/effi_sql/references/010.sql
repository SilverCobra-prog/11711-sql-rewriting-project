SELECT o_orderstatus FROM orders WHERE o_orderstatus = ANY(ARRAY['O', 'F', 'P'])
