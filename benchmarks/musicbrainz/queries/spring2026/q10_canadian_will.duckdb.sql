with canada_releases as (
    select distinct
        a.id
    from release as r
    join artist_credit as ac
        on ac.id = r.artist_credit
    join artist_credit_name as acn
        on acn.artist_credit = ac.id
    join artist as a
        on a.id = acn.artist
    join release_info AS ri
        on ri.release = r.id
    join area as ar
        on ar.id = ri.area
    where lower(a.name) like 'will%'
        and ar.name = 'Canada'
),
us_releases as (
    select distinct
        a.id
    from release as r
    join artist_credit as ac
        on ac.id = r.artist_credit
    join artist_credit_name as acn
        on acn.artist_credit = ac.id
    join artist as a
        on a.id = acn.artist
    join release_info AS ri
        on ri.release = r.id
    join area as ar
        on ar.id = ri.area
    where lower(a.name) like 'will%'
        and ar.name = 'United States'
),
canada_not_us as (
    select distinct
        a.name,
        ar.name as area
    from release as r
    join artist_credit as ac
        on ac.id = r.artist_credit
    join artist_credit_name as acn
        on acn.artist_credit = ac.id
    join artist as a
        on a.id = acn.artist
    join release_info AS ri
        on ri.release = r.id
    join area as ar
        on ar.id = ri.area
    where a.id in (select id from canada_releases)
      and a.id not in (select id from us_releases)
)
select 
    name as ARTIST_NAME,
    count(area) as RELEASE_COUNT,
    string_agg(    
        distinct area,
        ','
        order by regexp_replace(area, '[^a-zA-Z0-9\\s]', '', 'g')
    ) as AREA_NAMES
from canada_not_us
group by name
order by count(area) desc, name asc;