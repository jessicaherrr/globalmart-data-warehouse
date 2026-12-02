-- Two versions of the same customer must never be valid at the same moment. If they were, the
-- range join in fct_sales would match both and double-count the order.
with versions as (
    select * from {{ ref('dim_customer') }}
)

select
    earlier.customer_id,
    earlier.customer_key as earlier_key,
    later.customer_key as later_key,
    earlier.valid_to as earlier_valid_to,
    later.valid_from as later_valid_from
from versions as earlier
inner join versions as later
    on
        earlier.customer_id = later.customer_id
        and earlier.customer_key != later.customer_key
        and earlier.valid_from <= later.valid_from
        and earlier.valid_to > later.valid_from
