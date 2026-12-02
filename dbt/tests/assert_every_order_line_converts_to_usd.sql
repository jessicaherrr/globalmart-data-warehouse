-- Every order line needs a rate for its currency and month. A failure here usually means the
-- currency_rates seed hasn't been extended to the latest month, or a new currency appeared.
select
    order_line_id,
    currency_code,
    order_date,
    fx_rate_to_usd,
    net_revenue_usd
from {{ ref('int_order_lines__usd') }}
where fx_rate_to_usd is null or net_revenue_usd is null
