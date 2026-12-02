{{
    config(
        materialized='incremental',
        incremental_strategy='merge',
        unique_key='order_line_id',
        on_schema_change='append_new_columns',
        partition_by={'field': 'order_date', 'data_type': 'date', 'granularity': 'month'},
        cluster_by=['country_code', 'product_category'],
    )
}}

with order_lines as (
    select * from {{ ref('int_order_lines__usd') }}
    {% if is_incremental() %}
        -- Reprocess every order that changed within the lookback window before the newest change
        -- already in the table. That picks up new orders, status changes (shipped, returned) and
        -- orders that reached the warehouse late, as long as they are less than
        -- order_lookback_days late. The merge on order_line_id updates rows that already exist.
        where order_updated_at >= (
            select
                timestamp_sub(
                    max(existing.order_updated_at), interval {{ var('order_lookback_days') }} day
                )
            from {{ this }} as existing
        )
    {% endif %}
),

customers as (
    select * from {{ ref('dim_customer') }}
)

select
    order_lines.order_line_id,
    order_lines.order_id,
    order_lines.line_number,
    order_lines.order_date,
    order_lines.ordered_at,
    customers.customer_key,
    order_lines.customer_id,
    {{ surrogate_key(['order_lines.product_sku']) }} as product_key,
    order_lines.product_sku,
    -- Copied from dim_product because BigQuery can only cluster on the table's own columns,
    -- and category is the most common filter after date and country.
    order_lines.product_category,
    order_lines.country_code,
    order_lines.channel,
    order_lines.order_status,
    order_lines.counts_toward_revenue,
    order_lines.currency_code,
    order_lines.quantity,
    order_lines.unit_price_local,
    order_lines.gross_amount_local,
    order_lines.discount_amount_local,
    order_lines.net_amount_local,
    order_lines.fx_rate_to_usd,
    order_lines.gross_revenue_usd,
    order_lines.discount_usd,
    order_lines.net_revenue_usd,
    order_lines.order_updated_at,
    current_timestamp() as dbt_updated_at
from order_lines
-- The customer version that was current when the order was placed.
left join customers
    on
        order_lines.customer_id = customers.customer_id
        and order_lines.ordered_at >= customers.valid_from
        and order_lines.ordered_at < customers.valid_to
