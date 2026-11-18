SELECT * FROM operation WHERE operreg NOT IN (SELECT operreg FROM operation WHERE apptypeval = 'xxxx')
