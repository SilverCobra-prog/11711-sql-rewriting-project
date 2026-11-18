with release_filtered as (
    select distinct
        a.id AS artist_id,
        a.name AS artist_name,
        r.name AS release_name,
        ri.date_year AS date_year,
        ri.date_month AS date_month,
        ri.date_day AS date_day,
    from release as r
    join artist_credit as ac
        on ac.id = r.artist_credit
    join artist_credit_name as acn
        on acn.artist_credit = ac.id
    join artist as a
        on a.id = acn.artist
    join artist_type AS ap
        on ap.id = a.type
    join release_info AS ri
        on ri.release = r.id
    where ap.name = 'Orchestra'
        and ri.date_year is not null
        and ri.date_month is not null
        and ri.date_day is not null
),
release_ranked as (
    select *,
        row_number() over (
            partition by artist_id
            order by date_year asc, date_month asc, date_day asc, release_name asc
        ) as release_rank
    from release_filtered
),
first_release as (
    select 
        date_year,
        release_name,
        artist_name,
        artist_id
    from release_ranked 
    where release_rank = 1
        and date_year >= 2001
        and date_year <= 2010
),
second_release as (
    select 
        date_year,
        release_name,
        artist_name,
        artist_id
    from release_ranked 
    where release_rank = 2
        and date_year >= 2001
        and date_year <= 2010
)
select
    fr.date_year AS RELEASE_YEAR,
    fr.artist_name AS ARTIST_NAME,
    fr.release_name AS FIRST_RELEASE_NAME,
    sr.release_name AS SECOND_RELEASE_NAME
from first_release AS fr
join second_release AS sr
    on sr.artist_id = fr.artist_id
where sr.date_year = fr.date_year
order by 
    fr.date_year asc, 
    fr.artist_name asc, 
    fr.release_name asc,
    sr.release_name asc;