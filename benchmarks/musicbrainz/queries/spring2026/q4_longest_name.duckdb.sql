with max_len_area as (
    select distinct ar.name,
    max(length(a.name)) as max_len
    from artist as a
    join area as ar
        on a.area = ar.id
    where type = 
        (select id from artist_type where name = 'Group')
    group by ar.name
)
select distinct
    ar.name as AREA_NAME,
    a.name as ARTIST_NAME
from artist as a 
join area as ar
    on ar.id = a.area
join max_len_area as mla
    on mla.name = ar.name
where ar.name like 'Z%'
    and length(a.name) = mla.max_len
    and a.type = 
    (select id from artist_type where name = 'Group')
order by ar.name asc, a.name asc;