SELECT pm.pnlkind, MAX(p.sitelabel) AS max_site_label FROM plants p JOIN panel_models pm ON p.modhook = pm.modkey GROUP BY pm.pnlkind;
