-- Q3: website visit-to-purchase conversion rate by country.
-- Conversion = sessions with at least one purchase / all sessions. The checkout rate shows
-- where in the funnel each country drops off.
with sessions as (
    select * from {{ ref('fct_web_sessions') }}
),

geography as (
    select * from {{ ref('dim_geography') }}
)

select
    geography.country_name,
    count(*) as sessions,
    countif(sessions.has_purchase) as converted_sessions,
    round(100 * safe_divide(countif(sessions.has_purchase), count(*)), 2) as conversion_pct,
    round(100 * safe_divide(countif(sessions.reached_checkout), count(*)), 2) as reached_checkout_pct,
    round(100 * safe_divide(countif(sessions.is_bounce), count(*)), 1) as bounce_pct
from sessions
inner join geography
    on sessions.country_code = geography.country_code
where sessions.session_date between date '2025-12-01' and date '2026-11-30'
group by geography.country_name
order by conversion_pct desc
