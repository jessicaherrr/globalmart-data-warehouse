with source as (
    select * from {{ source('orders_db', 'order_items') }}
),

typed as (
    select
        order_item_id,
        order_id,
        safe_cast(line_number as int64) as line_number,
        upper(trim(product_sku)) as product_sku,
        safe_cast(quantity as int64) as quantity,
        -- numeric, not float64: money must add up exactly.
        safe_cast(unit_price as numeric) as unit_price_local,
        -- The source leaves the field empty when there is no discount.
        coalesce(safe_cast(discount_amount as numeric), 0) as discount_amount_local,
        safe_cast(_extracted_at as timestamp) as extracted_at,
        _loaded_at as loaded_at
    from source
),

-- Retried extracts load the same line twice; the rows are identical, so keep either one.
deduplicated as (
    select *
    from typed
    qualify row_number() over (partition by order_item_id order by extracted_at desc) = 1
)

select * from deduplicated
