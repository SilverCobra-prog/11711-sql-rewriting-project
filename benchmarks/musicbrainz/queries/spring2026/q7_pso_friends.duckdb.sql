with pb_release_ids as (
    select distinct
        r.id as release_id,
        r.artist_credit
    from release as r
    join artist_credit_name as acn
        on acn.artist_credit = r.artist_credit
    join artist as a
        on a.id = acn.artist
    where a.name = 'Pittsburgh Symphony Orchestra'
),
pb_release_artists as (
    select 
       r.release_id, 
       a.name
    from pb_release_ids as r
    join artist_credit as ac
        on r.artist_credit = ac.id
    join artist_credit_name as acn
        on ac.id = acn.artist_credit
    join artist as a
        on a.id = acn.artist
),
name_counts as (
  select
    name,
    COUNT(*) AS cnt
  from pb_release_artists
  group by name
)
select *
from name_counts
where cnt < (select max(cnt) FROM name_counts)
order by cnt desc, name
limit 15;