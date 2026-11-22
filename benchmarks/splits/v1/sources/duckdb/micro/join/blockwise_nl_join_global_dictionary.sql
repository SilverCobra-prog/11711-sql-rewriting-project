SELECT count(*), max(d.d_name), sum(f.q)
FROM inv i
JOIN dim d ON i.inv_date_sk = d.d_sk
LEFT JOIN fact f ON i.inv_item_sk = f.item_sk AND f.sold_date_sk = i.inv_date_sk
LEFT JOIN ret r ON i.inv_item_sk = r.r_item_sk OR r.r_date_sk >= 0;
