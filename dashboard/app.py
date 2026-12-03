"""GlobalMart sales dashboard. Reads only the marts and ml datasets.

    streamlit run dashboard/app.py

Credentials come from Application Default Credentials; in a shared setup this runs as the
globalmart-dashboard service account, which terraform gives read access to marts and ml only.
Every query is cached for an hour and capped by maximum_bytes_billed, and every fact query
filters on the partition column, so moving the filters around costs almost nothing.
The theme (navy, Inter, light background, no toolbar) is in .streamlit/config.toml.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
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
STATUS_LABELS = {
    "out_of_stock": "Out of stock",
    "stockout_risk": "Stockout risk",
    "overstock": "Overstock",
}
# Thresholds are the stockout_cover_days and overstock_cover_days vars in dbt_project.yml.
STATUS_HELP = {
    "out_of_stock": "No units on hand at the end of the day.",
    "stockout_risk": "Under 7 days of cover at the trailing 28-day sales rate.",
    "overstock": "Over 120 days of cover, or stock on hand with no sales in 28 days.",
}


@dataclass(frozen=True)
class ChartColors:
    # One slot per country in COUNTRIES order, colorblind-validated as adjacent pairs. A country
    # keeps its slot whichever countries are filtered in, so it has the same color in every chart.
    countries: tuple[str, ...]
    primary: str
    text: str
    muted_text: str
    surface: str


LIGHT = ChartColors(
    countries=("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2"),
    primary="#0e3d7e",
    text="#1b2433",
    muted_text="#5b6270",
    surface="#ffffff",
)
# The theme is light, but a viewer can still switch to dark in the app settings.
DARK = ChartColors(
    countries=("#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef"),
    primary="#6aabf1",
    text="#e6e8ec",
    muted_text="#a3a9b5",
    surface="#0e1117",
)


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


def kpis(params: tuple) -> dict[str, float]:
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
    # An empty period returns nulls; treat them as zero so the cards and deltas still render.
    values = pd.concat([sales.iloc[0], web.iloc[0]])
    return {name: float(value) if pd.notna(value) else 0.0 for name, value in values.items()}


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
            safe_divide(countif(has_purchase), count(*)) as conversion_rate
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


def inventory_status_counts() -> pd.DataFrame:
    """Products per stock status on the latest snapshot and 30 days before it."""
    return run_query(f"""
        with latest as (
            select max(snapshot_date) as snapshot_date
            from `{MARTS}.fct_inventory_daily`
        )

        select
            inv.stock_status,
            any_value(latest.snapshot_date) as snapshot_date,
            countif(inv.snapshot_date = latest.snapshot_date) as products_now,
            countif(inv.snapshot_date = date_sub(latest.snapshot_date, interval 30 day)) as products_before
        from `{MARTS}.fct_inventory_daily` as inv
        cross join latest
        where inv.snapshot_date in (latest.snapshot_date, date_sub(latest.snapshot_date, interval 30 day))
        group by inv.stock_status
    """)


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


def chart_colors() -> ChartColors:
    return DARK if st.context.theme.type == "dark" else LIGHT


def country_scale(colors: ChartColors) -> alt.Scale:
    return alt.Scale(domain=COUNTRIES, range=list(colors.countries))


def month_x(months: pd.Series) -> alt.X:
    """A month axis with one tick per month, shared so stacked charts line up."""
    # Without an explicit interval, Vega-Lite places ticks every few weeks and "%b %Y" then
    # prints the same month twice. labelFlush=False centres the first and last labels on their
    # ticks; flushed to the edges they collide with their neighbours and get dropped. The
    # padding keeps edge points inside the plot so charts with and without points line up.
    return alt.X(
        "month:T",
        title=None,
        scale=alt.Scale(domain=[months.min().isoformat(), months.max().isoformat()], padding=16),
        axis=alt.Axis(
            format="%b %Y",
            tickCount={"interval": "month", "step": 1},
            labelFlush=False,
            labelOverlap="greedy",
            grid=False,
        ),
    )


def revenue_area_chart(df: pd.DataFrame, colors: ChartColors) -> alt.LayerChart:
    # Stacked areas instead of one line per country: the US is about 40% of revenue, so separate
    # lines squeeze the other six countries into the bottom of the scale. Stacking keeps the
    # total readable and shows each country's share; the table view has exact numbers.
    present = [country for country in COUNTRIES if country in set(df["country"])]
    x = month_x(df["month"])
    areas = (
        alt.Chart(df.assign(stack_order=df["country"].map(COUNTRIES.index)))
        .mark_area(interpolate="monotone", stroke=colors.surface, strokeWidth=1.5)
        .encode(
            x=x,
            y=alt.Y(
                "revenue_usd:Q",
                stack="zero",
                title="Net revenue (USD)",
                axis=alt.Axis(format="$~s", tickCount=5, minExtent=56),
            ),
            color=alt.Color(
                "country:N",
                scale=country_scale(colors),
                legend=alt.Legend(title=None, orient="top", values=present),
            ),
            order=alt.Order("stack_order:Q"),
        )
    )

    # Hover anywhere over a month: a vertical rule plus a tooltip listing every country.
    wide = df.pivot(index="month", columns="country", values="revenue_usd").reset_index()
    wide["total"] = wide[present].sum(axis=1)
    hover = alt.selection_point(fields=["month"], nearest=True, on="pointerover", clear="pointerout", empty=False)
    tooltip = [
        alt.Tooltip("month:T", title="Month", format="%B %Y"),
        alt.Tooltip("total:Q", title="Total", format="$,.0f"),
    ] + [alt.Tooltip(f"{country}:Q", format="$,.0f") for country in present]
    selectors = (
        alt.Chart(wide)
        .mark_point(opacity=0, size=400)
        .encode(x=x, y="total:Q", tooltip=tooltip)
        .add_params(hover)
    )
    rule = (
        alt.Chart(wide)
        .mark_rule(color=colors.muted_text, strokeWidth=1)
        .encode(x=x, opacity=alt.condition(hover, alt.value(0.8), alt.value(0)))
    )
    return alt.layer(areas, rule, selectors).properties(height=320)


def growth_chart(df: pd.DataFrame, colors: ChartColors) -> alt.LayerChart:
    totals = df.groupby("month", as_index=False)["revenue_usd"].sum().sort_values("month")
    totals["growth"] = totals["revenue_usd"].pct_change()
    zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color=colors.muted_text, strokeDash=[3, 3]).encode(y="y:Q")
    line = (
        alt.Chart(totals.dropna(subset=["growth"]))
        .mark_line(color=colors.primary, strokeWidth=2, point=alt.OverlayMarkDef(size=64, filled=True))
        .encode(
            x=month_x(df["month"]),
            y=alt.Y(
                "growth:Q",
                title="vs. previous month",
                axis=alt.Axis(format="+.0%", tickCount=4, minExtent=56),
            ),
            tooltip=[
                alt.Tooltip("month:T", title="Month", format="%B %Y"),
                alt.Tooltip("growth:Q", title="Change", format="+.1%"),
                alt.Tooltip("revenue_usd:Q", title="Revenue", format="$,.0f"),
            ],
        )
    )
    return alt.layer(zero, line).properties(height=170)


def horizontal_bar_chart(
    df: pd.DataFrame,
    value: str,
    label: str,
    axis_title: str,
    axis_format: str,
    value_label: str,
    color: alt.Color | dict,
    tooltip: list,
    colors: ChartColors,
) -> alt.LayerChart:
    # Headroom on the right so the value labels at the end of the longest bar aren't clipped.
    domain_max = float(df[value].max()) * 1.2 if len(df) else 1.0
    base = alt.Chart(df).encode(
        x=alt.X(
            f"{value}:Q",
            title=axis_title,
            scale=alt.Scale(domain=[0, domain_max], nice=False),
            axis=alt.Axis(format=axis_format, tickCount=4),
            stack=None,
        ),
        y=alt.Y(
            f"{label}:N",
            sort=alt.EncodingSortField(field=value, op="sum", order="descending"),
            title=None,
            axis=alt.Axis(labelLimit=200),
        ),
        tooltip=tooltip,
    )
    bars = base.mark_bar(cornerRadiusEnd=4).encode(color=color)
    values = base.mark_text(align="left", dx=6, color=colors.text).encode(
        text=f"{value_label}:N"
    )
    return alt.layer(bars, values).properties(height=36 * max(len(df), 1))


def forecast_chart(df: pd.DataFrame, colors: ChartColors) -> alt.LayerChart:
    color = colors.primary
    x = month_x(df["month"])
    actuals = df[df["kind"] == "actual"].sort_values("month")
    forecast = df[df["kind"] == "forecast"]
    # The dashed line starts at the last actual month so the two read as one continuous series.
    forecast_line = pd.concat([actuals.tail(1), forecast])

    band = alt.Chart(forecast).mark_area(opacity=0.18, color=color).encode(
        x=x,
        y=alt.Y("lower:Q", title="Units"),
        y2="upper:Q",
        tooltip=[alt.Tooltip("month:T", format="%B %Y"), alt.Tooltip("lower:Q", title="90% low", format=",.0f"),
                 alt.Tooltip("upper:Q", title="90% high", format=",.0f")],
    )
    actual = alt.Chart(actuals).mark_line(strokeWidth=2, color=color).encode(
        x=x, y="units:Q",
        tooltip=[alt.Tooltip("month:T", format="%B %Y"), alt.Tooltip("units:Q", title="Units sold", format=",.0f")],
    )
    predicted = alt.Chart(forecast_line).mark_line(
        strokeWidth=2, color=color, strokeDash=[6, 4], point=alt.OverlayMarkDef(size=64, filled=True, color=color)
    ).encode(
        x=x, y="units:Q",
        tooltip=[alt.Tooltip("month:T", format="%B %Y"), alt.Tooltip("units:Q", title="Forecast", format=",.0f")],
    )
    return alt.layer(band, actual, predicted).properties(height=320)


# ---------------------------------------------------------------------------- page


def render_sidebar_filters() -> tuple[date, date, list[str]]:
    latest = latest_order_date()
    default_start = (latest - timedelta(days=364)).replace(day=1)
    with st.sidebar:
        st.header("Filters")
        picked = st.date_input("Order dates", value=(default_start, latest), max_value=latest)
        countries = st.multiselect("Countries", COUNTRIES, default=COUNTRIES)
        st.caption("Filters apply to Overview and Customers. Inventory and Forecast show the latest data for all countries.")
    start, end = picked if isinstance(picked, tuple) and len(picked) == 2 else (default_start, latest)
    return start, end, countries or COUNTRIES


def previous_period(start: date, end: date) -> tuple[date, date]:
    """The period of the same length that ends the day before start."""
    previous_end = start - timedelta(days=1)
    return previous_end - (end - start), previous_end


def percent_change(current: float, previous: float) -> str | None:
    return f"{current / previous - 1:+.1%}" if previous else None


def render_kpis(start: date, end: date, countries: list[str]) -> None:
    previous_start, previous_end = previous_period(start, end)
    now = kpis(filter_params(start, end, countries))
    before = kpis(filter_params(previous_start, previous_end, countries))
    aov_now = now["revenue"] / now["orders"] if now["orders"] else 0.0
    aov_before = before["revenue"] / before["orders"] if before["orders"] else 0.0
    conversion_change = (
        f"{100 * (now['conversion_rate'] - before['conversion_rate']):+.2f} pp" if before["conversion_rate"] else None
    )

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Net revenue", f"${now['revenue']:,.0f}", percent_change(now["revenue"], before["revenue"]),
              border=True, help="Net of discounts, in USD. Excludes cancelled and returned orders.")
    c2.metric("Orders", f"{int(now['orders']):,}", percent_change(now["orders"], before["orders"]), border=True)
    c3.metric("Average order", f"${aov_now:,.2f}", percent_change(aov_now, aov_before), border=True)
    c4.metric("Web conversion", f"{now['conversion_rate']:.2%}", conversion_change,
              border=True, help="Sessions with a purchase / all sessions.")
    st.caption(f"Changes compare with the previous period of the same length: "
               f"{previous_start:%b %-d, %Y} to {previous_end:%b %-d, %Y}.")


def render_overview(start: date, end: date, countries: list[str], colors: ChartColors) -> None:
    params = filter_params(start, end, countries)
    render_kpis(start, end, countries)

    st.subheader("Monthly revenue by country")
    revenue = monthly_revenue_by_country(params)
    if revenue.empty:
        st.info("No orders in the selected dates.")
        return
    st.altair_chart(revenue_area_chart(revenue, colors), width="stretch")
    st.caption("Total revenue, change vs. previous month")
    st.altair_chart(growth_chart(revenue, colors), width="stretch")
    with st.expander("Show as table"):
        table = revenue.pivot(index="month", columns="country", values="revenue_usd")
        table = table[[country for country in COUNTRIES if country in table.columns]]
        table.index = table.index.strftime("%b %Y")
        st.dataframe(table, column_config={c: st.column_config.NumberColumn(format="dollar") for c in table.columns})

    left, right = st.columns(2, gap="large")
    with left:
        st.subheader("Revenue by category")
        categories = revenue_by_category(params)
        # Formatted in pandas so every bar uses the same unit; d3's "s" format mixes k and M.
        categories["revenue_label"] = (categories["revenue_usd"] / 1000).map("${:,.0f}k".format)
        st.altair_chart(horizontal_bar_chart(
            categories, "revenue_usd", "category", "Net revenue (USD)", "$~s", "revenue_label",
            color=alt.value(colors.primary),
            tooltip=["category:N", alt.Tooltip("revenue_usd:Q", title="Revenue", format="$,.0f"),
                     alt.Tooltip("orders:Q", title="Orders", format=",")],
            colors=colors,
        ), width="stretch")
    with right:
        st.subheader("Visit-to-purchase conversion")
        conversion = conversion_by_country(params)
        conversion["conversion_label"] = conversion["conversion_rate"].map("{:.2%}".format)
        st.altair_chart(horizontal_bar_chart(
            conversion, "conversion_rate", "country", "Sessions with a purchase", ".0%", "conversion_label",
            color=alt.Color("country:N", scale=country_scale(colors), legend=None),
            tooltip=["country:N", alt.Tooltip("sessions:Q", format=","),
                     alt.Tooltip("converted_sessions:Q", title="With a purchase", format=","),
                     alt.Tooltip("conversion_rate:Q", title="Conversion", format=".2%")],
            colors=colors,
        ), width="stretch")


def render_customers(start: date, end: date, countries: list[str]) -> None:
    st.subheader("Top customers by spend")
    st.caption("Top 20 in the selected dates and countries. Customer IDs are pseudonymous; names and emails stay in raw.")
    st.dataframe(
        top_customers(filter_params(start, end, countries)),
        hide_index=True,
        column_config={
            "customer_id": "Customer",
            "orders": "Orders",
            "total_spend_usd": st.column_config.NumberColumn("Total spend", format="dollar"),
            "avg_order_usd": st.column_config.NumberColumn("Average order", format="dollar"),
            "last_order": st.column_config.DateColumn("Last order", format="MMM D, YYYY"),
        },
    )


def render_inventory() -> None:
    counts = inventory_status_counts().set_index("stock_status")
    snapshot_date = counts["snapshot_date"].iloc[0]
    st.subheader("Stock health")
    st.caption(f"As of {snapshot_date:%b %-d, %Y}, compared with 30 days earlier. Fewer is better for all three.")
    for col, (status, label) in zip(st.columns(len(STATUS_LABELS)), STATUS_LABELS.items()):
        now = int(counts["products_now"].get(status, 0))
        before = int(counts["products_before"].get(status, 0))
        col.metric(label, now, now - before, delta_color="inverse", delta_description="vs. 30 days earlier",
                   border=True, help=STATUS_HELP[status])

    st.subheader("Products at risk")
    at_risk = inventory_at_risk()
    st.dataframe(
        at_risk.assign(stock_status=at_risk["stock_status"].map(STATUS_LABELS)),
        hide_index=True,
        column_config={
            # Pixel widths that add up to the content width at 1440px, so the table doesn't scroll sideways.
            "product_sku": st.column_config.TextColumn("SKU", width=95),
            "product_name": st.column_config.TextColumn("Product", width=270),
            "category": st.column_config.TextColumn("Category", width=140),
            "stock_status": st.column_config.TextColumn("Status", width=110),
            "quantity_on_hand": st.column_config.NumberColumn("On hand", format="localized", width=75),
            "quantity_on_order": st.column_config.NumberColumn("On order", format="localized", width=80),
            "avg_daily_units_sold": st.column_config.NumberColumn("Daily sales", format="%.1f", width=90),
            "days_of_cover": st.column_config.NumberColumn("Days of cover", format="%.0f", width=105),
        },
    )


def render_forecast(colors: ChartColors) -> None:
    st.subheader("Demand forecast, next 3 months")
    history = forecast_with_history()
    category = st.selectbox("Category", sorted(history["category"].unique()))
    st.altair_chart(forecast_chart(history[history["category"] == category], colors), width="stretch")
    st.caption("Solid line: units sold. Dashed line: ARIMA_PLUS forecast. Band: 90% prediction interval.")


def main() -> None:
    st.set_page_config(page_title="GlobalMart Sales Performance", layout="wide")
    start, end, countries = render_sidebar_filters()
    colors = chart_colors()

    st.title("GlobalMart Sales Performance")
    st.caption("Revenue, customers, inventory and demand for seven countries, read from the BigQuery marts.")

    overview, customers, inventory, forecast = st.tabs(["Overview", "Customers", "Inventory", "Forecast"])
    with overview:
        render_overview(start, end, countries, colors)
    with customers:
        render_customers(start, end, countries)
    with inventory:
        render_inventory()
    with forecast:
        render_forecast(colors)

    st.divider()
    st.caption("All data is synthetic, generated by data_generator/generate.py with a fixed seed. "
               "Query results are cached for an hour.")


if __name__ == "__main__":
    main()
