-- The tracker sends no session id, so sessions are rebuilt here with the usual rule: a new
-- session starts when a browser (anonymous_id) has been inactive for the timeout or longer.
with events as (
    select * from {{ ref('stg_web__events') }}
),

with_previous_event as (
    select
        *,
        lag(event_at) over (partition by anonymous_id order by event_at, event_id) as previous_event_at
    from events
),

session_starts as (
    select
        *,
        case
            when previous_event_at is null then 1
            when
                timestamp_diff(event_at, previous_event_at, minute) >= {{ var('session_timeout_minutes') }}
                then 1
            else 0
        end as is_session_start
    from with_previous_event
),

-- A running count of session starts gives each event the number of the session it belongs to.
numbered as (
    select
        *,
        sum(is_session_start) over (
            partition by anonymous_id
            order by event_at, event_id
            rows between unbounded preceding and current row
        ) as session_number
    from session_starts
),

with_session_start as (
    select
        *,
        min(event_at) over (partition by anonymous_id, session_number) as session_started_at
    from numbered
)

-- The id is built from the session's start time rather than session_number, so it stays the
-- same if older events are ever reprocessed or dropped.
select
    {{ surrogate_key(['anonymous_id', 'session_started_at']) }} as session_id,
    session_started_at,
    row_number() over (
        partition by anonymous_id, session_number
        order by event_at, event_id
    ) as event_number_in_session,
    event_id,
    anonymous_id,
    customer_id,
    event_type,
    event_at,
    page_path,
    utm_source,
    utm_medium,
    product_sku,
    order_id,
    device_type,
    country_code
from with_session_start
