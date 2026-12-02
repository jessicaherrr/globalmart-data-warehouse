-- fct_sales must hold exactly the order lines in int_order_lines__usd, with the same amounts.
-- This catches lines lost by an incremental run and lines duplicated by the customer range join.
with fact as (
    select
        count(*) as line_count,
        sum(net_amount_local) as net_amount_local
    from {{ ref('fct_sales') }}
),

source_lines as (
    select
        count(*) as line_count,
        sum(net_amount_local) as net_amount_local
    from {{ ref('int_order_lines__usd') }}
)

select
    fact.line_count as fact_lines,
    source_lines.line_count as source_lines,
    fact.net_amount_local as fact_amount,
    source_lines.net_amount_local as source_amount
from fact
cross join source_lines
where
    fact.line_count != source_lines.line_count
    or fact.net_amount_local != source_lines.net_amount_local
