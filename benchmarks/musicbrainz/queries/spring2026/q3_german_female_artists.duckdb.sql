with female_germans as (
    select distinct
        ri.date_year,
        ri.date_month,
        ri.date_day,
        ri.date_year || '-' || ri.date_month || '-' || ri.date_day as RELEASE_DATE,
        r.name as RELEASE_NAME,
        a.id as ARTIST_ID
    from release as r 
    join artist_credit as ac
        on ac.id = r.artist_credit
    join artist_credit_name as acn
        on acn.artist_credit = ac.id
    join artist as a
        on a.id = acn.artist
    join release_info as ri 
        on ri.release = r.id
    where r.language = 
        (select id from language where name = 'German')
        and a.gender = 
        (select id from gender where name = 'Female')
        and ri.date_year is not null
        and ri.date_month is not null
        and ri.date_day is not null
)
select 
    fg.RELEASE_DATE,
    fg.RELEASE_NAME,
    a.name as ARTIST_NAME
from female_germans as fg
join artist as a 
     on fg.ARTIST_ID = a.id
order by 
    fg.date_year desc,
    fg.date_month desc,
    fg.date_day desc,
    fg.RELEASE_NAME asc,
    a.name asc
limit 10;
