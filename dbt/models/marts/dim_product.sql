-- Type 1: price and category changes overwrite the old values. Nobody has asked for revenue by
-- historical category yet; if they do, this becomes a snapshot like dim_customer.
with products as (
    select * from {{ ref('stg_inventory__products') }}
)

select
    {{ surrogate_key(['product_sku']) }} as product_key,
    product_sku,
    product_name,
    category,
    subcategory,
    list_price_usd,
    unit_cost_usd,
    warehouse_country_code,
    launched_on
from products
