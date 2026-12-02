-- Every foreign key in every fact table must point at an existing dimension row. One test for
-- all three facts; a failing row names the fact table and the key that found no match.
-- Dimension keys are unique (tested separately), so the left joins can't multiply rows.
with sales as (
    select * from {{ ref('fct_sales') }}
),

inventory as (
    select * from {{ ref('fct_inventory_daily') }}
),

sessions as (
    select * from {{ ref('fct_web_sessions') }}
),

customers as (
    select * from {{ ref('dim_customer') }}
),

products as (
    select * from {{ ref('dim_product') }}
),

geography as (
    select * from {{ ref('dim_geography') }}
),

dates as (
    select * from {{ ref('dim_date') }}
),

sales_orders as (
    select distinct order_id from sales
),

sales_orphans as (
    select
        'fct_sales' as fact_table,
        sales.order_line_id as fact_id,
        case
            when customers.customer_key is null then 'customer_key'
            when products.product_key is null then 'product_key'
            when geography.country_code is null then 'country_code'
            when dates.date_day is null then 'order_date'
        end as missing_key
    from sales
    left join customers on sales.customer_key = customers.customer_key
    left join products on sales.product_key = products.product_key
    left join geography on sales.country_code = geography.country_code
    left join dates on sales.order_date = dates.date_day
),

inventory_orphans as (
    select
        'fct_inventory_daily' as fact_table,
        concat(inventory.product_sku, ' ', cast(inventory.snapshot_date as string)) as fact_id,
        case
            when products.product_key is null then 'product_key'
            when dates.date_day is null then 'snapshot_date'
        end as missing_key
    from inventory
    left join products on inventory.product_key = products.product_key
    left join dates on inventory.snapshot_date = dates.date_day
),

session_orphans as (
    select
        'fct_web_sessions' as fact_table,
        sessions.session_id as fact_id,
        case
            when geography.country_code is null then 'country_code'
            when dates.date_day is null then 'session_date'
            -- A purchase on the website must exist as an order in fct_sales.
            when sessions.order_id is not null and sales_orders.order_id is null then 'order_id'
        end as missing_key
    from sessions
    left join geography on sessions.country_code = geography.country_code
    left join dates on sessions.session_date = dates.date_day
    left join sales_orders on sessions.order_id = sales_orders.order_id
),

all_orphans as (
    select * from sales_orphans
    union all
    select * from inventory_orphans
    union all
    select * from session_orphans
)

select *
from all_orphans
where missing_key is not null
