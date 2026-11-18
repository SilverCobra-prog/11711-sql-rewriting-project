SELECT sitekey AS id, sitelabel AS forename, sitelabel AS surname FROM (SELECT sitekey, sitelabel, COUNT(*) OVER (PARTITION BY sitelabel) as label_count FROM plants) sub WHERE label_count > 1
