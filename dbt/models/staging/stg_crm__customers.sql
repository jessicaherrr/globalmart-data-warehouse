-- Names, street address and postal code are deliberately not selected: no model downstream
-- needs them, and data that never leaves the raw dataset can't leak from the marts.
with source as (
    select * from {{ source('crm', 'customers') }}
),

country_aliases as (
    select * from {{ ref('country_aliases') }}
),

cleaned as (
    select
        customer_id,
        nullif(lower(trim(email)), '') as email_cleaned,
        nullif(regexp_replace(phone, r'[^0-9]', ''), '') as phone_digits,
        trim(city) as city,
        upper(trim(country)) as country_raw,
        upper(trim(marketing_opt_in)) = 'Y' as is_marketing_opt_in,
        safe_cast(created_at as timestamp) as created_at,
        safe_cast(updated_at as timestamp) as updated_at,
        _loaded_at as loaded_at
    from source
),

validated as (
    select
        *,
        coalesce(
            regexp_contains(email_cleaned, r'^[^@\s]+@[^@\s]+\.[a-z]{2,}$'), false
        ) as is_email_valid,
        coalesce(length(phone_digits) >= 7, false) as is_phone_valid
    from cleaned
)

select
    validated.customer_id,
    case when validated.is_email_valid then {{ hash_pii('validated.email_cleaned') }} end as email_hash,
    case
        when validated.is_email_valid then split(validated.email_cleaned, '@')[offset(1)]
    end as email_domain,
    validated.is_email_valid,
    case when validated.is_phone_valid then {{ hash_pii('validated.phone_digits') }} end as phone_hash,
    validated.city,
    country_aliases.country_code,
    validated.is_marketing_opt_in,
    validated.created_at,
    validated.updated_at,
    validated.loaded_at
from validated
left join country_aliases
    on validated.country_raw = country_aliases.alias
