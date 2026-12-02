-- Next-3-months demand forecast per product category with BigQuery ML ARIMA_PLUS.
-- Run with `make forecast`. ml/run_sql.py sends this file to BigQuery as one script and prints
-- the result of the last statement (the model's fitted parameters).

-- 1. Training data: units per category per month. Cancelled orders never shipped, so they are
-- not demand; returns are, because the customer did want the product when they ordered.
-- Materialising this 192-row table first matters for cost: CREATE MODEL bills the bytes its
-- SELECT reads once per candidate model, so it should read this small table, not fct_sales.
create or replace table globalmart_ml.category_monthly_units as
select
    date_trunc(order_date, month) as order_month,
    product_category,
    sum(quantity) as units_sold
from globalmart_marts.fct_sales
where order_status != 'cancelled'
group by order_month, product_category;

-- 2. One ARIMA_PLUS model per category, fitted in a single statement via time_series_id_col.
-- auto_arima_max_order = 2 is the default, written out because it sets the cost: 6 candidate
-- models per series (12 when a differencing step is needed).
-- clean_spikes_and_dips is off because with only two Novembers in the data, Black Friday
-- could be treated as an outlier and smoothed away, and it is the month we most need to get right.
create or replace model globalmart_ml.category_demand_arima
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
from globalmart_ml.category_monthly_units;

-- 3. The forecast table the dashboard reads. Demand can't be negative, so the lower bound is
-- floored at zero.
create or replace table globalmart_ml.category_demand_forecast as
select
    product_category,
    date(forecast_timestamp) as forecast_month,
    round(forecast_value) as forecast_units,
    greatest(round(prediction_interval_lower_bound), 0) as lower_bound_units,
    round(prediction_interval_upper_bound) as upper_bound_units,
    confidence_level,
    current_timestamp() as forecast_created_at
from ml.forecast(
    model globalmart_ml.category_demand_arima,
    struct(3 as horizon, 0.9 as confidence_level)
);

-- 4. What auto-ARIMA chose per category. A seasonal_periods value of NO_SEASONALITY means two
-- years was not enough history for it to trust a yearly pattern.
select
    product_category,
    non_seasonal_p,
    non_seasonal_d,
    non_seasonal_q,
    has_drift,
    seasonal_periods,
    has_step_changes,
    round(aic, 1) as aic
-- The linter's BigQuery dialect knows ml.forecast but not ml.arima_evaluate, hence the noqa.
from ml.arima_evaluate(model globalmart_ml.category_demand_arima)  -- noqa: LT01
order by product_category;
