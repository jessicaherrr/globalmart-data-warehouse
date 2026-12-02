-- Q1: monthly revenue by country and product category, in USD.
-- The date filter prunes fct_sales partitions; the country and category filters use the
-- clustering. Change the range or drop the country filter to see the full table.
with sales as (
    select * from {{ ref('fct_sales') }}
),

geography as (
    select * from {{ ref('dim_geography') }}
)

select
    date_trunc(sales.order_date, month) as order_month,
    geography.region,
    geography.country_name,
    sales.product_category,
    count(distinct sales.order_id) as orders,
    sum(sales.quantity) as units,
    round(sum(sales.net_revenue_usd), 2) as net_revenue_usd
from sales
inner join geography
    on sales.country_code = geography.country_code
where
    sales.order_date between date '2026-01-01' and date '2026-11-30'
    and sales.counts_toward_revenue
group by order_month, geography.region, geography.country_name, sales.product_category
order by order_month asc, net_revenue_usd desc
