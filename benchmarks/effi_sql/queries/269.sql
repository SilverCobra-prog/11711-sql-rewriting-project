WITH filtered_plants AS (
    SELECT modhook, sitelabel
    FROM plants
),
filtered_models AS (
    SELECT modkey, pnlkind
    FROM panel_models
)
SELECT fm.pnlkind, MAX(fp.sitelabel) AS max_site_label
FROM filtered_plants fp
JOIN filtered_models fm ON fp.modhook = fm.modkey
GROUP BY fm.pnlkind;
