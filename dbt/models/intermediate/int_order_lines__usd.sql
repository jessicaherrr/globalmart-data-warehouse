with orders as (
    select * from {{ ref('stg_orders_db__orders') }}
),

order_items as (
    select * from {{ ref('stg_orders_db__order_items') }}
),

products as (
    select * from {{ ref('stg_inventory__products') }}
),

currency_rates as (
    select * from {{ ref('currency_rates') }}
),

-- Inner join on orders: a line whose order header hasn't arrived yet waits for the next run.
order_lines as (
    select
        order_items.order_item_id as order_line_id,
        orders.order_id,
        order_items.line_number,
        orders.customer_id,
        orders.ordered_at,
        orders.order_date,
        orders.order_status,
        orders.channel,
        orders.ship_country_code as country_code,
        orders.currency_code,
        orders.updated_at as order_updated_at,
        order_items.product_sku,
        products.category as product_category,
        order_items.quantity,
        order_items.unit_price_local,
        order_items.quantity * order_items.unit_price_local as gross_amount_local,
        order_items.discount_amount_local
    from order_items
    inner join orders
        on order_items.order_id = orders.order_id
    left join products
        on order_items.product_sku = products.product_sku
),

-- Monthly average rate for the month the order was placed. A missing rate leaves the USD
-- amounts null, which the not_null tests on fct_sales turn into a failed build.
converted as (
    select
        order_lines.*,
        order_lines.gross_amount_local - order_lines.discount_amount_local as net_amount_local,
        currency_rates.usd_per_unit as fx_rate_to_usd
    from order_lines
    left join currency_rates
        on
            order_lines.currency_code = currency_rates.currency_code
            and date_trunc(order_lines.order_date, month) = currency_rates.rate_month
)

select
    order_line_id,
    order_id,
    line_number,
    customer_id,
    ordered_at,
    order_date,
    order_status,
    order_status not in ('cancelled', 'returned') as counts_toward_revenue,
    channel,
    country_code,
    currency_code,
    order_updated_at,
    product_sku,
    product_category,
    quantity,
    unit_price_local,
    gross_amount_local,
    discount_amount_local,
    net_amount_local,
    fx_rate_to_usd,
    round(gross_amount_local * fx_rate_to_usd, 2) as gross_revenue_usd,
    round(discount_amount_local * fx_rate_to_usd, 2) as discount_usd,
    round(net_amount_local * fx_rate_to_usd, 2) as net_revenue_usd
from converted
