-- One row per version of a customer (SCD type 2). Facts join on customer_id plus their event
-- time falling between valid_from and valid_to, which gives the customer as they were at the
-- time, for example the country they lived in when they placed an order.
with snapshot as (
    select * from {{ ref('snap_customers') }}
),

versions as (
    select
        *,
        row_number() over (partition by customer_id order by dbt_valid_from) as version_number
    from snapshot
)

select
    dbt_scd_id as customer_key,
    customer_id,
    version_number,
    email_hash,
    email_domain,
    is_email_valid,
    phone_hash,
    city,
    country_code,
    is_marketing_opt_in,
    created_at as signed_up_at,
    -- The snapshot only sees the CRM when it runs, so the first version it captured can start
    -- after signup. Stretching that version back to signup lets orders placed in the gap find
    -- a customer row. A change that happened inside the gap is lost either way.
    case
        when version_number = 1 then least(created_at, dbt_valid_from)
        else dbt_valid_from
    end as valid_from,
    coalesce(dbt_valid_to, timestamp '9999-12-31 23:59:59') as valid_to,
    dbt_valid_to is null as is_current
from versions
