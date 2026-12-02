with source as (
    select * from {{ source('inventory', 'products') }}
),

country_aliases as (
    select * from {{ ref('country_aliases') }}
),

typed as (
    select
        upper(trim(product_sku)) as product_sku,
        trim(product_name) as product_name,
        trim(category) as category,
        trim(subcategory) as subcategory,
        safe_cast(list_price_usd as numeric) as list_price_usd,
        safe_cast(unit_cost_usd as numeric) as unit_cost_usd,
        upper(trim(warehouse_country)) as warehouse_country_raw,
        safe_cast(launched_on as date) as launched_on,
        _loaded_at as loaded_at
    from source
)

select
    typed.product_sku,
    typed.product_name,
    typed.category,
    typed.subcategory,
    typed.list_price_usd,
    typed.unit_cost_usd,
    country_aliases.country_code as warehouse_country_code,
    typed.launched_on,
    typed.loaded_at
from typed
left join country_aliases
    on typed.warehouse_country_raw = country_aliases.alias
