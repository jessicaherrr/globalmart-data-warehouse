-- Backtest: hold out the last three months, train on the rest, and compare the forecast error
-- with a seasonal-naive baseline (same month last year). If ARIMA can't beat the baseline,
-- the forecast isn't worth showing to anyone.
-- Run `make forecast` first; this reads globalmart_ml.category_monthly_units.
-- The generator's data ends on 2026-11-30, so the holdout is September to November 2026.

create or replace model globalmart_ml.category_demand_arima_backtest
options (
    model_type = 'ARIMA_PLUS',
    time_series_timestamp_col = 'order_month',
    time_series_data_col = 'units_sold',
    time_series_id_col = 'product_category',
    data_frequency = 'MONTHLY',
    horizon = 3,
    auto_arima_max_order = 2,
    clean_spikes_and_dips = false
) as
select
    order_month,
    product_category,
    units_sold
from globalmart_ml.category_monthly_units
where order_month < date '2026-09-01';

with forecast as (
    select
        product_category,
        date(forecast_timestamp) as order_month,
        forecast_value
    from ml.forecast(
        model globalmart_ml.category_demand_arima_backtest,
        struct(3 as horizon, 0.9 as confidence_level)
    )
),

actuals as (
    select *
    from globalmart_ml.category_monthly_units
    where order_month >= date '2026-09-01'
),

same_month_last_year as (
    select
        product_category,
        date_add(order_month, interval 12 month) as order_month,
        units_sold as naive_forecast
    from globalmart_ml.category_monthly_units
),

compared as (
    select
        actuals.product_category,
        actuals.order_month,
        actuals.units_sold,
        forecast.forecast_value,
        same_month_last_year.naive_forecast
    from actuals
    inner join forecast
        on
            actuals.product_category = forecast.product_category
            and actuals.order_month = forecast.order_month
    inner join same_month_last_year
        on
            actuals.product_category = same_month_last_year.product_category
            and actuals.order_month = same_month_last_year.order_month
)

-- MAPE: mean absolute percentage error over the three holdout months.
select
    product_category,
    round(100 * avg(abs(forecast_value - units_sold) / units_sold), 1) as arima_mape_pct,
    round(100 * avg(abs(naive_forecast - units_sold) / units_sold), 1) as seasonal_naive_mape_pct
from compared
group by product_category

union all

select
    'ALL CATEGORIES' as product_category,
    round(100 * avg(abs(forecast_value - units_sold) / units_sold), 1) as arima_mape_pct,
    round(100 * avg(abs(naive_forecast - units_sold) / units_sold), 1) as seasonal_naive_mape_pct
from compared
order by product_category;
