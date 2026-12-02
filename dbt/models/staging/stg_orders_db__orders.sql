with source as (
    select * from {{ source('orders_db', 'orders') }}
),

country_aliases as (
    select * from {{ ref('country_aliases') }}
),

typed as (
    select
        order_id,
        customer_id,
        safe_cast(order_ts as timestamp) as ordered_at,
        lower(trim(order_status)) as order_status,
        lower(trim(channel)) as channel,
        upper(trim(ship_country)) as ship_country_raw,
        upper(trim(currency_code)) as currency_code,
        safe_cast(updated_at as timestamp) as updated_at,
        safe_cast(_extracted_at as timestamp) as extracted_at,
        _loaded_at as loaded_at
    from source
),

-- The extract has one row per status change, plus exact duplicates from retried batches.
-- The latest change is the order's current state.
latest_version as (
    select *
    from typed
    qualify row_number() over (
        partition by order_id
        order by updated_at desc, extracted_at desc
    ) = 1
)

select
    latest_version.order_id,
    latest_version.customer_id,
    latest_version.ordered_at,
    date(latest_version.ordered_at) as order_date,
    latest_version.order_status,
    latest_version.channel,
    country_aliases.country_code as ship_country_code,
    latest_version.currency_code,
    latest_version.updated_at,
    latest_version.extracted_at,
    latest_version.loaded_at
from latest_version
left join country_aliases
    on latest_version.ship_country_raw = country_aliases.alias
