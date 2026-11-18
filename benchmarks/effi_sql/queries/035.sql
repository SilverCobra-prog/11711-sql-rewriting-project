WITH filter_list AS (SELECT unnest(ARRAY['RAIL','TRUCK','SHIP','AIR','MAIL','FOB','REG AIR','AIR FREIGHT']) AS shipmode) SELECT l.* FROM lineitem l JOIN filter_list f ON l.l_shipmode = f.shipmode
