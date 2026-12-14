-- The newest collection day's postings that fit the search: remote anywhere,
-- or any work mode in the Budapest area (CLAUDE.md, section 5).
-- "Newest day" instead of today, so the table is right whenever it is built.
--
-- Since 2026-12-14 the same job can come from several sources: a LinkedIn alert,
-- profession.hu and the company's own job system (ATS). A posting is the same job
-- when company, title and city match. It is shown only once in 60 days:
--   * if it was already collected on an earlier day (from any source), it is dropped;
--   * if it comes from several sources on the same day, the ATS row stays (it has
--     the full text), then profession.hu, then the alert e-mails.
-- The company names are made uniform first (seeds/company_aliases.csv, generated
-- from config/ats_cegek.json): "Bosch Hungary" and "Bosch" are the same company.

with postings as (

    select * from {{ ref('stg_job_postings') }}

),

aliases as (

    select alias, company from {{ ref('company_aliases') }}

),

latest_day as (

    select max(collected_on) as collected_on from postings

),

keyed as (

    select
        p.*,
        lower(coalesce(a.company, trim(p.company), ''))         as company_key,
        lower(regexp_replace(trim(p.title), '\s+', ' ', 'g'))   as title_key,
        case
            when p.location ilike '%budapest%' then 'budapest'
            when p.work_mode = 'remote'        then 'remote'
            else lower(trim(split_part(coalesce(p.location, ''), ',', 1)))
        end                                                     as city_key,
        case
            when p.source in ('greenhouse', 'lever', 'smartrecruiters', 'workday') then 1
            when p.source = 'profession.hu'                                         then 2
            else 3
        end                                                     as source_rank
    from postings p
    left join aliases a
        on lower(trim(p.company)) = a.alias

),

newest as (

    select k.*
    from keyed k
    join latest_day d on k.collected_on = d.collected_on
    where k.work_mode = 'remote'
       or k.is_budapest_area

),

deduplicated as (

    select n.*
    from newest n
    where not exists (
        select 1
        from keyed other
        where other.company_key = n.company_key
          and other.title_key   = n.title_key
          and other.city_key    = n.city_key
          and other.job_id     <> n.job_id
          and (
                -- the same job on an earlier day, in the last 60 days
                (other.collected_on <  n.collected_on
                 and other.collected_on >= n.collected_on - 60)
                -- the same job today from a better source (or the same source, smaller id)
             or (other.collected_on = n.collected_on
                 and (other.source_rank < n.source_rank
                      or (other.source_rank = n.source_rank and other.job_id < n.job_id)))
          )
    )

)

select
    collected_on,
    job_id,
    source,
    title,
    company,
    location,
    work_mode,
    has_salary,
    salary_info,
    url,
    techs_raw,
    description
from deduplicated
order by work_mode, company
