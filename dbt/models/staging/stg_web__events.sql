with source as (
    select * from {{ source('web', 'events') }}
),

country_aliases as (
    select * from {{ ref('country_aliases') }}
),

typed as (
    select
        event_id,
        anonymous_id,
        nullif(customer_id, '') as customer_id,
        lower(event_type) as event_type,
        safe.parse_timestamp('%Y-%m-%dT%H:%M:%E*SZ', event_ts) as event_at,
        page_url,
        regexp_extract(page_url, r'^https?://[^/]+(/[^?#]*)') as page_path,
        regexp_extract(page_url, r'[?&]utm_source=([^&#]+)') as utm_source,
        regexp_extract(page_url, r'[?&]utm_medium=([^&#]+)') as utm_medium,
        upper(trim(product_sku)) as product_sku,
        order_id,
        lower(context.device_type) as device_type,
        upper(trim(context.geo_country)) as geo_country_raw,
        _loaded_at as loaded_at
    from source
),

-- The tracking pipeline delivers at least once, so the same event_id can arrive twice.
deduplicated as (
    select *
    from typed
    qualify row_number() over (partition by event_id order by loaded_at) = 1
)

select
    deduplicated.event_id,
    deduplicated.anonymous_id,
    deduplicated.customer_id,
    deduplicated.event_type,
    deduplicated.event_at,
    date(deduplicated.event_at) as event_date,
    deduplicated.page_url,
    deduplicated.page_path,
    deduplicated.utm_source,
    deduplicated.utm_medium,
    deduplicated.product_sku,
    deduplicated.order_id,
    deduplicated.device_type,
    country_aliases.country_code,
    deduplicated.loaded_at
from deduplicated
left join country_aliases
    on deduplicated.geo_country_raw = country_aliases.alias
