with customers as (
    select * from {{ ref('stg_crm__customers') }}
)

select
    {{ surrogate_key(['customer_id']) }} as customer_key,
    customer_id,
    email_hash,
    email_domain,
    is_email_valid,
    phone_hash,
    city,
    country_code,
    is_marketing_opt_in,
    created_at as signed_up_at
from customers
