{{
    config(
        partition_by={'field': 'session_date', 'data_type': 'date', 'granularity': 'month'},
        cluster_by=['country_code', 'traffic_source'],
    )
}}

with events as (
    select * from {{ ref('int_web_events__sessionized') }}
),

session_totals as (
    select
        session_id,
        anonymous_id,
        min(event_at) as session_started_at,
        max(event_at) as session_ended_at,
        -- A visitor can log in partway through; any customer_id seen in the session counts.
        max(customer_id) as customer_id,
        count(*) as event_count,
        countif(event_type = 'page_view') as page_views,
        countif(event_type = 'product_view') as product_views,
        countif(event_type = 'add_to_cart') as add_to_cart_events,
        countif(event_type = 'checkout_start') > 0 as reached_checkout,
        countif(event_type = 'purchase') as purchases,
        max(order_id) as order_id
    from events
    group by session_id, anonymous_id
),

-- Country, device and traffic source are taken from the landing event.
landing_events as (
    select
        session_id,
        country_code,
        device_type,
        page_path as landing_page_path,
        coalesce(utm_source, 'direct') as traffic_source,
        utm_medium
    from events
    where event_number_in_session = 1
)

select
    session_totals.session_id,
    date(session_totals.session_started_at) as session_date,
    session_totals.session_started_at,
    session_totals.session_ended_at,
    timestamp_diff(session_totals.session_ended_at, session_totals.session_started_at, second)
        as duration_seconds,
    session_totals.anonymous_id,
    session_totals.customer_id,
    landing_events.country_code,
    landing_events.device_type,
    landing_events.traffic_source,
    landing_events.utm_medium,
    landing_events.landing_page_path,
    session_totals.event_count,
    session_totals.page_views,
    session_totals.product_views,
    session_totals.add_to_cart_events,
    session_totals.reached_checkout,
    session_totals.purchases,
    session_totals.purchases > 0 as has_purchase,
    session_totals.order_id,
    session_totals.event_count = 1 as is_bounce
from session_totals
inner join landing_events
    on session_totals.session_id = landing_events.session_id
