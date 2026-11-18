SELECT MIN(DATE_PART(['year', 'month', 'day', 'decade', 'century'], d)['year']) FROM dates
