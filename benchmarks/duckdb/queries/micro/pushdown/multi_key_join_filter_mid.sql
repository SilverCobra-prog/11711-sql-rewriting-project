SELECT count(*), sum(f.payload)
FROM fact f
JOIN dim d ON f.item = d.item AND f.ticket = d.ticket;
