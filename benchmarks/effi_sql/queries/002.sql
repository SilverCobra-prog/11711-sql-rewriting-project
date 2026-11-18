SELECT d.month, d.year,
       (SELECT COUNT(*) FROM orders t WHERE EXTRACT(MONTH FROM t.o_orderdate) = d.month AND EXTRACT(YEAR FROM t.o_orderdate) = d.year AND t.o_orderstatus = 'F') AS acc_completed,
       (SELECT COUNT(*) FROM orders t WHERE EXTRACT(MONTH FROM t.o_orderdate) = d.month AND EXTRACT(YEAR FROM t.o_orderdate) = d.year AND t.o_orderstatus = 'O') AS acc_start
FROM (SELECT DISTINCT EXTRACT(MONTH FROM o.o_orderdate) AS month, EXTRACT(YEAR FROM o.o_orderdate) AS year FROM orders o) d;
