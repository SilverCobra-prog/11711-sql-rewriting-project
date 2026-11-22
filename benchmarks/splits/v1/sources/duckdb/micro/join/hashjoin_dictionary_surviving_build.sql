SELECT d.d_label, COUNT(*) AS cnt
FROM dim d
JOIN fact1 f1 ON d.d_key = f1.f1_dkey
JOIN fact2 f2 ON f1.f1_k2 = f2.f2_k2
JOIN fact3 f3 ON f2.f2_k3 = f3.f3_k3
GROUP BY d.d_label;
