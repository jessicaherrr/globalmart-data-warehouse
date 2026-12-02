-- Q5: next 3 months demand forecast by category, next to the same months last year.
-- The forecast table is written by ml/forecast_demand.sql (`make forecast`), not by dbt.
with forecast as (
    select * from {{ source('ml', 'category_demand_forecast') }}
),

history as (
    select * from {{ source('ml', 'category_monthly_units') }}
)

select
    forecast.product_category,
    forecast.forecast_month,
    forecast.forecast_units,
    forecast.lower_bound_units,
    forecast.upper_bound_units,
    history.units_sold as units_same_month_last_year,
    round(100 * safe_divide(forecast.forecast_units - history.units_sold, history.units_sold), 1)
        as change_vs_last_year_pct
from forecast
left join history
    on
        forecast.product_category = history.product_category
        and date_sub(forecast.forecast_month, interval 12 month) = history.order_month
order by forecast.product_category, forecast.forecast_month
