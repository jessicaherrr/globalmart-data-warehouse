{{
    config(
        partition_by={'field': 'snapshot_date', 'data_type': 'date', 'granularity': 'month'},
        cluster_by=['product_category', 'product_sku'],
    )
}}

with stock_levels as (
    select * from {{ ref('stg_inventory__stock_levels') }}
),

products as (
    select * from {{ ref('stg_inventory__products') }}
),

daily_units_sold as (
    select * from {{ ref('int_inventory__daily_units_sold') }}
),

joined as (
    select
        stock_levels.snapshot_date,
        stock_levels.product_sku,
        products.category as product_category,
        stock_levels.quantity_on_hand,
        stock_levels.quantity_on_order,
        stock_levels.reorder_point,
        coalesce(daily_units_sold.units_sold, 0) as units_sold
    from stock_levels
    inner join products
        on stock_levels.product_sku = products.product_sku
    left join daily_units_sold
        on
            stock_levels.product_sku = daily_units_sold.product_sku
            and stock_levels.snapshot_date = daily_units_sold.order_date
),

-- 28-day trailing average. The stock extract has one row per product for every day since
-- launch, so 27 preceding rows plus the current one is exactly the last 28 days. BigQuery
-- needs a literal here, which is why this isn't a dbt var like the thresholds below.
with_demand as (
    select
        *,
        avg(units_sold) over (
            partition by product_sku
            order by snapshot_date
            rows between 27 preceding and current row
        ) as avg_daily_units_sold
    from joined
),

with_cover as (
    select
        *,
        safe_divide(quantity_on_hand, avg_daily_units_sold) as days_of_cover
    from with_demand
)

select
    snapshot_date,
    {{ surrogate_key(['product_sku']) }} as product_key,
    product_sku,
    product_category,
    quantity_on_hand,
    quantity_on_order,
    reorder_point,
    units_sold,
    round(avg_daily_units_sold, 3) as avg_daily_units_sold,
    round(days_of_cover, 1) as days_of_cover,
    case
        when quantity_on_hand = 0 then 'out_of_stock'
        when days_of_cover < {{ var('stockout_cover_days') }} then 'stockout_risk'
        -- No sales in the whole window but stock on the shelf is overstock too.
        when days_of_cover > {{ var('overstock_cover_days') }} or days_of_cover is null then 'overstock'
        else 'healthy'
    end as stock_status
from with_cover
