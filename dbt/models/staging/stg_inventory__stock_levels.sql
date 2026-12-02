with source as (
    select * from {{ source('inventory', 'stock_levels') }}
)

select
    safe_cast(snapshot_date as date) as snapshot_date,
    upper(trim(product_sku)) as product_sku,
    safe_cast(quantity_on_hand as int64) as quantity_on_hand,
    safe_cast(quantity_on_order as int64) as quantity_on_order,
    safe_cast(reorder_point as int64) as reorder_point,
    _loaded_at as loaded_at
from source
