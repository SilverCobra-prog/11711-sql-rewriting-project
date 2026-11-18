with release_filtered as (
    select distinct
        r.id as id,
        r.name as RELEASE_NAME,
        a.name as ARTIST_NAME,
        a.id as artist_id
    from release as r
    join artist_credit as ac
        on ac.id = r.artist_credit
    join artist_credit_name as acn
        on acn.artist_credit = ac.id
    join artist as a
        on a.id = acn.artist
    join area as ar
        on ar.id = a.area
    where a.begin_date_year = 1989
        and ar.name = 'United States'
),
most_accomplished AS (
    select
        artist_id,
        count(*) AS cnt
    from release_filtered
    group by artist_id
    order by cnt desc
    limit 10
),
release_ordered as (
    select distinct
        rf.RELEASE_NAME,
        rf.ARTIST_NAME,
        rf.artist_id,
        ma.cnt,
        ri.date_year,
        ri.date_month, 
        ri.date_day,
    from release_filtered as rf
    join most_accomplished as ma
        on ma.artist_id = rf.artist_id
    join release_info as ri
        on ri.release = rf.id
    where ri.date_year is not null
        and ri.date_month is not null
        and ri.date_day is not null
),
release_ranked as (
    select *,
        row_number() over (
            partition by artist_id
            order by date_year asc, date_month asc, date_day asc
        ) as release_rank
    from release_ordered
)
select
    ARTIST_NAME,
    RELEASE_NAME,
    date_year || '-' || date_month || '-' || date_day as RELEASE_DATE
from release_ranked
where release_rank <= 5
order by cnt desc, ARTIST_NAME asc, RELEASE_NAME asc, release_rank asc;
