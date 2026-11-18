with symphonies as (
    select distinct
        a.id,
        a.name,
        ri.date_year,
        count(distinct r.id) as cnt
    from release as r
    join artist_credit as ac
        on ac.id = r.artist_credit
    join artist_credit_name as acn
        on acn.artist_credit = ac.id
    join artist as a
        on a.id = acn.artist
    join artist_type as ap
        on a.type = ap.id
    join medium as m
        on m.release = r.id
    join medium_format as mf
        on m.format = mf.id
    join release_info AS ri
        on ri.release = r.id
    where lower(a.name) like '%symphony%'
        and ap.name = 'Orchestra'
        and mf.name ilike '%CD%'
        and ri.date_year is not null
    group by ri.date_year, a.id, a.name
),
most_releases as (
    select distinct
        id,
        name,
        date_year,
        cnt,
        row_number() over (
            partition by id
            order by cnt desc, date_year asc
        ) as rn
    from symphonies
)
select 
    name as ARTIST_NAME,
    date_year as YEAR,
    cnt as CD_RELEASE_COUNT
from most_releases
where cnt >= 3
    and rn = 1
order by cnt desc, name asc;