SELECT l."STATION_name" FROM "Location" l WHERE (SELECT COUNT(*) FROM "StationEquipmentType" set WHERE set.station_name = l."STATION_name") = (SELECT COUNT(*) FROM "EquipmentType");
