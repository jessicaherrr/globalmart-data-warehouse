-- Cancelled orders never leave the warehouse, so they don't reduce stock or count as demand.
-- Returned orders did ship, so they count.
with order_lines as (
    select * from {{ ref('int_order_lines__usd') }}
)

select
    product_sku,
    order_date,
    sum(quantity) as units_sold
from order_lines
where order_status != 'cancelled'
group by product_sku, order_date
