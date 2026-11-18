select distinct 
    a.name as ARTIST_NAME
from artist as a 
join area as ar
  on ar.id = a.area
join artist_credit_name as acn
    on a.id = acn.artist
join artist_credit as ac
    on ac.id = acn.artist_credit
join artist_type as ap
    on a.type = ap.id
where a.begin_date_year between 1970 and 1979
    and ar.name = 'England'
    and ac.artist_count = 1
    and ap.name = 'Person'
order by a.name;