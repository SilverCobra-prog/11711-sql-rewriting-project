SELECT *
FROM big_table as bt
WHERE
exists(
   SELECT *
		 FROM medium_2
			 INNER JOIN medium_1
				 ON ((medium_2.id = medium_1.fk_to_medium_2))
		 WHERE  
		   (medium_1.fk_to_big % 7 = bt.id % 7)
)
