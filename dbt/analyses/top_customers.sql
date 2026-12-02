-- Q2: top customers by total spend and purchase frequency, with a simple RFM segment.
-- Each of recency, frequency and monetary value is split into quartiles (4 = best) across all
-- customers who bought something; the segment rules are a starting point for marketing to tune.
with sales as (
    select * from {{ ref('fct_sales') }}
    where counts_toward_revenue
),

current_customers as (
    select * from {{ ref('dim_customer') }}
    where is_current
),

per_customer as (
    select
        customer_id,
        count(distinct order_id) as orders,
        round(sum(net_revenue_usd), 2) as total_spend_usd,
        min(order_date) as first_order_date,
        max(order_date) as last_order_date
    from sales
    group by customer_id
),

scored as (
    select
        per_customer.*,
        date_diff((select max(sales.order_date) from sales), per_customer.last_order_date, day)
            as days_since_last_order,
        ntile(4) over (order by per_customer.last_order_date) as recency_score,
        ntile(4) over (order by per_customer.orders) as frequency_score,
        ntile(4) over (order by per_customer.total_spend_usd) as monetary_score
    from per_customer
)

select
    scored.customer_id,
    current_customers.country_code,
    scored.orders,
    scored.total_spend_usd,
    round(scored.total_spend_usd / scored.orders, 2) as avg_order_usd,
    scored.first_order_date,
    scored.last_order_date,
    scored.days_since_last_order,
    case
        when
            scored.recency_score = 4 and scored.frequency_score >= 3 and scored.monetary_score >= 3
            then 'champion'
        when scored.recency_score >= 3 and scored.frequency_score >= 3 then 'loyal'
        when scored.recency_score <= 2 and scored.monetary_score >= 3 then 'at risk, high value'
        when scored.recency_score = 4 and scored.frequency_score = 1 then 'new'
        else 'other'
    end as segment
from scored
inner join current_customers
    on scored.customer_id = current_customers.customer_id
order by scored.total_spend_usd desc
limit 50
