-- Q4: products at risk of stockout or overstock on the latest day.
-- Stockout risk first (sorted by how soon they run out), then overstock (by excess cover).
-- The tied-up value for overstock uses current unit cost.
with inventory as (
    select * from {{ ref('fct_inventory_daily') }}
),

products as (
    select * from {{ ref('dim_product') }}
),

latest_day as (
    select max(snapshot_date) as snapshot_date from inventory
)

select
    inventory.stock_status,
    products.product_sku,
    products.product_name,
    products.category,
    inventory.quantity_on_hand,
    inventory.quantity_on_order,
    inventory.avg_daily_units_sold,
    inventory.days_of_cover,
    round(inventory.quantity_on_hand * products.unit_cost_usd, 2) as stock_value_usd
from inventory
inner join latest_day
    on inventory.snapshot_date = latest_day.snapshot_date
inner join products
    on inventory.product_key = products.product_key
where inventory.stock_status in ('out_of_stock', 'stockout_risk', 'overstock')
order by
    case inventory.stock_status
        when 'out_of_stock' then 1
        when 'stockout_risk' then 2
        else 3
    end,
    inventory.days_of_cover
