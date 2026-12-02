-- The date itself is the key. Integer yyyymmdd keys come from row-store warehouses; in
-- BigQuery a DATE column joins just as well and is readable in every query.
with days as (
    select date_day
    from unnest(
        generate_date_array(date '{{ var("date_spine_start") }}', date '{{ var("date_spine_end") }}')
    ) as date_day
)

select
    date_day,
    extract(year from date_day) as calendar_year,
    extract(quarter from date_day) as calendar_quarter,
    extract(month from date_day) as month_number,
    format_date('%B', date_day) as month_name,
    date_trunc(date_day, month) as month_start,
    date_trunc(date_day, isoweek) as iso_week_start,
    extract(isoweek from date_day) as iso_week_number,
    format_date('%A', date_day) as day_name,
    -- BigQuery numbers days 1 (Sunday) to 7 (Saturday).
    extract(dayofweek from date_day) in (1, 7) as is_weekend
from days
