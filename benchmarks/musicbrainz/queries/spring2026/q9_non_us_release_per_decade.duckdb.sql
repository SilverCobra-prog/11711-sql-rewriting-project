WITH decades AS (
  select *
  from (
    values
      ('1930s', 1930, 1939),
      ('1940s', 1940, 1949),
      ('1950s', 1950, 1959),
      ('1960s', 1960, 1969),
      ('1970s', 1970, 1979)
  ) as a (name, start_year, end_year)
),
foreign_releases as (
    select distinct
        d.name,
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
    join release_info AS ri
        on ri.release = r.id
    join area as ar
        on ar.id = a.area
    join area as ar2
        on ar2.id = ri.area
    join decades as d
        on ri.date_year between d.start_year and d.end_year
    where ar.name = 'United States'
        and ap.name = 'Group'
        and a.begin_date_year between 1930 and 1979
        and ri.date_year between (a.begin_date_year - a.begin_date_year % 10) 
            and (a.begin_date_year - a.begin_date_year % 10) + 9
        and ar2.name != 'United States'
        and ri.date_year is not null
    group by d.name
)
select 
    name as DECADE,
    cnt as RELEASE_COUNT
from foreign_releases
order by name asc;