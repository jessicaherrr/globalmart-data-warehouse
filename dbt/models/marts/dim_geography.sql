with countries as (
    select * from {{ ref('countries') }}
)

select
    country_code,
    country_name,
    region,
    currency_code
from countries
