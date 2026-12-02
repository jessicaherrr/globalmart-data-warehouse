"""GlobalMart sales dashboard. Reads only the marts and ml datasets.

    streamlit run dashboard/app.py

Credentials come from Application Default Credentials; in a shared setup this runs as the
globalmart-dashboard service account, which terraform gives read access to marts and ml only.
Every query is cached for an hour and capped by maximum_bytes_billed, and every fact query
filters on the partition column, so moving the filters around costs almost nothing.
"""

from __future__ import annotations

import os
from datetime import date, timedelta

import altair as alt
import pandas as pd
import streamlit as st
from dotenv import load_dotenv
from google.cloud import bigquery

MARTS = "globalmart_marts"
ML = "globalmart_ml"
MAXIMUM_BYTES_BILLED = 1_000_000_000
COUNTRIES = ["US", "GB", "DE", "FR", "JP", "ES", "NL"]

# Categorical slots in a fixed, colorblind-validated order. Each country owns one slot no matter
# which countries are filtered in, so a line never changes color when another is removed.
SERIES_LIGHT = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2"]
SERIES_DARK = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef"]
STATUS_LABELS = {
    "out_of_stock": "Out of stock",
    "stockout_risk": "Stockout risk (<7 days cover)",
    "overstock": "Overstock (>120 days cover)",
}


# ---------------------------------------------------------------------------- data access


@st.cache_resource
def get_client() -> bigquery.Client:
    load_dotenv()
    return bigquery.Client(project=os.environ["GCP_PROJECT_ID"], location=os.getenv("BQ_LOCATION", "US"))


@st.cache_data(ttl=3600, show_spinner=False)
def run_query(sql: str, params: tuple[tuple[str, str, object], ...] = ()) -> pd.DataFrame:
    """Run a parameterised query. params are (name, BigQuery type, value); a list value is an array."""
    query_params = [
        bigquery.ArrayQueryParameter(name, kind, list(value))
        if isinstance(value, (list, tuple))
        else bigquery.ScalarQueryParameter(name, kind, value)
        for name, kind, value in params
    ]
    job_config = bigquery.QueryJobConfig(query_parameters=query_params, maximum_bytes_billed=MAXIMUM_BYTES_BILLED)
    return get_client().query(sql, job_config=job_config).to_dataframe()


def filter_params(start: date, end: date, countries: list[str]) -> tuple:
    return (("start_date", "DATE", start), ("end_date", "DATE", end), ("countries", "STRING", tuple(countries)))


def latest_order_date() -> date:
    df = run_query(f"select max(order_date) as d from `{MARTS}.fct_sales`")
    return df["d"].iloc[0]


def kpis(params: tuple) -> pd.Series:
    sales = run_query(f"""
        select
            sum(net_revenue_usd) as revenue,
            count(distinct order_id) as orders
        from `{MARTS}.fct_sales`
        where order_date between @start_date and @end_date
            and country_code in unnest(@countries)
            and counts_toward_revenue
    """, params)
    web = run_query(f"""
        select safe_divide(countif(has_purchase), count(*)) as conversion_rate
        from `{MARTS}.fct_web_sessions`
        where session_date between @start_date and @end_date
            and country_code in unnest(@countries)
    """, params)
    return pd.concat([sales.iloc[0], web.iloc[0]])


def monthly_revenue_by_country(params: tuple) -> pd.DataFrame:
    df = run_query(f"""
        select
            date_trunc(order_date, month) as month,
            country_code as country,
            cast(round(sum(net_revenue_usd), 0) as float64) as revenue_usd
        from `{MARTS}.fct_sales`
        where order_date between @start_date and @end_date
            and country_code in unnest(@countries)
            and counts_toward_revenue
        group by month, country
        order by month
    """, params)
    return df.assign(month=pd.to_datetime(df["month"]))


def revenue_by_category(params: tuple) -> pd.DataFrame:
    return run_query(f"""
        select
            product_category as category,
            cast(round(sum(net_revenue_usd), 0) as float64) as revenue_usd,
            count(distinct order_id) as orders
        from `{MARTS}.fct_sales`
        where order_date between @start_date and @end_date
            and country_code in unnest(@countries)
            and counts_toward_revenue
        group by category
    """, params)


def conversion_by_country(params: tuple) -> pd.DataFrame:
    return run_query(f"""
        select
            country_code as country,
            count(*) as sessions,
            countif(has_purchase) as converted_sessions,
            round(100 * safe_divide(countif(has_purchase), count(*)), 2) as conversion_pct
        from `{MARTS}.fct_web_sessions`
        where session_date between @start_date and @end_date
            and country_code in unnest(@countries)
        group by country
    """, params)


def top_customers(params: tuple) -> pd.DataFrame:
    return run_query(f"""
        select
            customer_id,
            count(distinct order_id) as orders,
            round(sum(net_revenue_usd), 2) as total_spend_usd,
            round(sum(net_revenue_usd) / count(distinct order_id), 2) as avg_order_usd,
            max(order_date) as last_order
        from `{MARTS}.fct_sales`
        where order_date between @start_date and @end_date
            and country_code in unnest(@countries)
            and counts_toward_revenue
        group by customer_id
        order by total_spend_usd desc
        limit 20
    """, params)


def inventory_at_risk() -> pd.DataFrame:
    return run_query(f"""
        select
            inv.product_sku,
            p.product_name,
            inv.product_category as category,
            inv.stock_status,
            inv.quantity_on_hand,
            inv.quantity_on_order,
            inv.avg_daily_units_sold,
            inv.days_of_cover
        from `{MARTS}.fct_inventory_daily` as inv
        inner join `{MARTS}.dim_product` as p using (product_key)
        where inv.snapshot_date = (select max(snapshot_date) from `{MARTS}.fct_inventory_daily`)
            and inv.stock_status != 'healthy'
        order by inv.stock_status, inv.days_of_cover
    """)


def forecast_with_history() -> pd.DataFrame:
    actuals = run_query(f"""
        select product_category as category, order_month as month, units_sold as units, 'actual' as kind,
            cast(null as float64) as lower, cast(null as float64) as upper
        from `{ML}.category_monthly_units`
    """)
    forecast = run_query(f"""
        select product_category as category, forecast_month as month, forecast_units as units,
            'forecast' as kind, lower_bound_units as lower, upper_bound_units as upper
        from `{ML}.category_demand_forecast`
    """)
    history = pd.concat([actuals, forecast], ignore_index=True)
    return history.assign(month=pd.to_datetime(history["month"]), units=history["units"].astype(float))


# ---------------------------------------------------------------------------- charts


def series_colors() -> list[str]:
    return SERIES_DARK if st.context.theme.type == "dark" else SERIES_LIGHT


def revenue_line_chart(df: pd.DataFrame) -> alt.Chart:
    colors = alt.Scale(domain=COUNTRIES, range=series_colors())
    return (
        alt.Chart(df)
        .mark_line(strokeWidth=2, point=alt.OverlayMarkDef(size=36, filled=True))
        .encode(
            x=alt.X("month:T", title=None, axis=alt.Axis(format="%b %Y")),
            y=alt.Y("revenue_usd:Q", title="Net revenue (USD)", axis=alt.Axis(format="$,.0f")),
            color=alt.Color("country:N", scale=colors, title="Country"),
            tooltip=[
                alt.Tooltip("month:T", format="%B %Y"),
                "country:N",
                alt.Tooltip("revenue_usd:Q", title="Revenue", format="$,.0f"),
            ],
        )
        .properties(height=320)
    )


def horizontal_bar_chart(df: pd.DataFrame, value: str, label: str, title: str, fmt: str, tooltip: list) -> alt.Chart:
    return (
        alt.Chart(df)
        .mark_bar(cornerRadiusEnd=4, color=series_colors()[0])
        .encode(
            x=alt.X(f"{value}:Q", title=title, axis=alt.Axis(format=fmt)),
            y=alt.Y(f"{label}:N", sort="-x", title=None),
            tooltip=tooltip,
        )
        .properties(height=36 * max(len(df), 1))
    )


def forecast_chart(df: pd.DataFrame) -> alt.LayerChart:
    color = series_colors()[0]
    x = alt.X("month:T", title=None, axis=alt.Axis(format="%b %Y"))
    actuals = df[df["kind"] == "actual"].sort_values("month")
    forecast = df[df["kind"] == "forecast"]
    # The dashed line starts at the last actual month so the two read as one continuous series.
    forecast_line = pd.concat([actuals.tail(1), forecast])

    band = alt.Chart(forecast).mark_area(opacity=0.18, color=color).encode(
        x=x,
        y=alt.Y("lower:Q", title="Units"),
        y2="upper:Q",
        tooltip=[alt.Tooltip("month:T", format="%B %Y"), alt.Tooltip("lower:Q", title="90% low"),
                 alt.Tooltip("upper:Q", title="90% high")],
    )
    actual = alt.Chart(actuals).mark_line(strokeWidth=2, color=color).encode(
        x=x, y="units:Q",
        tooltip=[alt.Tooltip("month:T", format="%B %Y"), alt.Tooltip("units:Q", title="Units sold")],
    )
    predicted = alt.Chart(forecast_line).mark_line(strokeWidth=2, color=color, strokeDash=[6, 4], point=True).encode(
        x=x, y="units:Q",
        tooltip=[alt.Tooltip("month:T", format="%B %Y"), alt.Tooltip("units:Q", title="Forecast")],
    )
    return alt.layer(band, actual, predicted).properties(height=300)


# ---------------------------------------------------------------------------- page


def render_filters() -> tuple[date, date, list[str]]:
    latest = latest_order_date()
    default_start = (latest - timedelta(days=364)).replace(day=1)
    col_dates, col_countries = st.columns([1, 2])
    picked = col_dates.date_input("Order dates", value=(default_start, latest), max_value=latest)
    countries = col_countries.multiselect("Countries", COUNTRIES, default=COUNTRIES)
    start, end = picked if isinstance(picked, tuple) and len(picked) == 2 else (default_start, latest)
    return start, end, countries or COUNTRIES


def render_kpis(params: tuple) -> None:
    k = kpis(params)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Net revenue", f"${k['revenue']:,.0f}")
    c2.metric("Orders", f"{int(k['orders']):,}")
    c3.metric("Average order", f"${k['revenue'] / k['orders']:,.2f}" if k["orders"] else "-")
    c4.metric("Web conversion", f"{100 * k['conversion_rate']:.2f}%")


def main() -> None:
    st.set_page_config(page_title="GlobalMart sales", layout="wide")
    st.title("GlobalMart sales")
    st.caption("Synthetic data from data_generator/generate.py. Revenue excludes cancelled and returned orders.")

    start, end, countries = render_filters()
    params = filter_params(start, end, countries)
    render_kpis(params)

    st.subheader("Monthly revenue by country")
    revenue = monthly_revenue_by_country(params)
    st.altair_chart(revenue_line_chart(revenue), width="stretch")
    with st.expander("Show as table"):
        st.dataframe(revenue.pivot(index="month", columns="country", values="revenue_usd"))

    left, right = st.columns(2)
    with left:
        st.subheader("Revenue by category")
        categories = revenue_by_category(params)
        st.altair_chart(horizontal_bar_chart(
            categories, "revenue_usd", "category", "Net revenue (USD)", "$,.0f",
            ["category:N", alt.Tooltip("revenue_usd:Q", title="Revenue", format="$,.0f"), "orders:Q"],
        ), width="stretch")
    with right:
        st.subheader("Visit-to-purchase conversion")
        conversion = conversion_by_country(params)
        st.altair_chart(horizontal_bar_chart(
            conversion, "conversion_pct", "country", "Sessions with a purchase (%)", ".1f",
            ["country:N", "sessions:Q", "converted_sessions:Q", alt.Tooltip("conversion_pct:Q", title="Conversion %")],
        ), width="stretch")

    st.subheader("Top customers by spend")
    st.dataframe(top_customers(params), hide_index=True)

    st.subheader("Products at risk today")
    at_risk = inventory_at_risk()
    counts = at_risk["stock_status"].value_counts()
    cols = st.columns(len(STATUS_LABELS))
    for col, (status, label) in zip(cols, STATUS_LABELS.items()):
        col.metric(label, int(counts.get(status, 0)))
    st.dataframe(
        at_risk.assign(stock_status=at_risk["stock_status"].map(STATUS_LABELS)),
        hide_index=True,
    )

    st.subheader("Demand forecast, next 3 months")
    history = forecast_with_history()
    category = st.selectbox("Category", sorted(history["category"].unique()))
    st.altair_chart(forecast_chart(history[history["category"] == category]), width="stretch")
    st.caption("Solid line: units sold. Dashed line: ARIMA_PLUS forecast. Band: 90% prediction interval.")


if __name__ == "__main__":
    main()
