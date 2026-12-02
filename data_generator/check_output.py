"""Check the generator output: row counts, and that every planned data problem actually occurs.

If a change to generate.py accidentally removes one of the messy cases, the dbt models that
clean it would no longer be exercised. This script fails loudly when that happens.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

RATES_SEED = Path(__file__).resolve().parents[1] / "dbt" / "seeds" / "currency_rates.csv"
VALID_EMAIL = r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$"


def read_sources(data_dir: Path) -> dict[str, pd.DataFrame]:
    tables = {
        name: pd.read_csv(data_dir / f"{name}.csv", dtype=str, keep_default_na=False, na_values=[""])
        for name in [
            "orders_db__orders",
            "orders_db__order_items",
            "crm__customers_history",
            "inventory__products",
            "inventory__stock_levels",
        ]
    }
    tables["web__events"] = pd.read_json(data_dir / "web__events.jsonl", lines=True, dtype=False)
    return tables


def run_checks(t: dict[str, pd.DataFrame]) -> list[tuple[str, bool, str]]:
    orders, items = t["orders_db__orders"], t["orders_db__order_items"]
    crm, products = t["crm__customers_history"], t["inventory__products"]
    stock, events = t["inventory__stock_levels"], t["web__events"]
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, passed: bool, detail: object) -> None:
        checks.append((name, bool(passed), str(detail)))

    # volumes
    n_orders = orders["order_id"].nunique()
    check("~50k distinct orders", 49_000 <= n_orders <= 50_000, f"{n_orders:,}")
    n_customers = crm["customer_id"].nunique()
    check("10k distinct customers", n_customers == 10_000, f"{n_customers:,}")
    check("500 products", len(products) == 500, len(products))
    check("~200k web events", 195_000 <= len(events) <= 200_000, f"{len(events):,}")
    span = f"{orders['order_ts'].min()[:10]} to {orders['order_ts'].max()[:10]}"
    check("orders span 2 years", orders["order_ts"].min() < "2024-12-02" and orders["order_ts"].max() > "2026-11-29", span)

    # country spelled differently per system
    us_forms = {
        "orders 'US'": bool((orders["ship_country"] == "US").any()),
        "inventory 'USA'": bool((products["warehouse_country"] == "USA").any()),
        "crm 'United States'": bool((crm["country"] == "United States").any()),
        "crm 'USA'": bool((crm["country"] == "USA").any()),
        "web 'us'": bool((events["context"].str["geo_country"] == "us").any()),
    }
    check("US spelled 5 ways across systems", all(us_forms.values()), us_forms)
    check("orders use both 'UK' and 'GB'", {"UK", "GB"} <= set(orders["ship_country"]), sorted(orders["ship_country"].unique()))
    country = crm["country"]
    noisy = (country != country.str.strip()) | (country == country.str.lower()) | (
        (country == country.str.upper()) & (country.str.len() > 3)
    )
    check("crm country has case/whitespace noise", noisy.any(), f"{noisy.sum()} rows, e.g. {country[noisy].head(3).tolist()}")

    # currencies and FX coverage
    currencies = set(orders["currency_code"])
    check("four currencies", currencies == {"USD", "EUR", "GBP", "JPY"}, sorted(currencies))
    rates = pd.read_csv(RATES_SEED)
    rate_keys = set(zip(rates["currency_code"], rates["rate_month"].str[:7]))
    order_keys = set(zip(orders["currency_code"], orders["order_ts"].str[:7]))
    missing = order_keys - rate_keys
    check("every currency/month has a rate", not missing, f"{len(missing)} missing")

    # duplicate loads
    dup_orders = orders.duplicated().sum()
    dup_items = items.duplicated().sum()
    check("exact duplicate order rows", dup_orders > 0, f"{dup_orders} rows")
    check("exact duplicate order item rows", dup_items > 0, f"{dup_items} rows")

    # late-arriving orders and status updates
    placed = orders[orders["order_status"] == "placed"].drop_duplicates()
    delay = pd.to_datetime(placed["_extracted_at"]) - pd.to_datetime(placed["order_ts"])
    late = (delay > pd.Timedelta(days=1)).sum()
    check("late-arriving orders (>1 day)", late > 0, f"{late} orders, max delay {delay.max()}")
    statuses_per_order = orders.groupby("order_id")["order_status"].nunique()
    check("orders with status updates", (statuses_per_order > 1).sum() > 0, f"{(statuses_per_order > 1).sum():,} orders")
    latest_status = orders.sort_values("updated_at").groupby("order_id")["order_status"].last().value_counts()
    check("all five statuses present", len(latest_status) == 5, latest_status.to_dict())

    # SCD2: customers whose address or country changes
    versions = crm.groupby("customer_id").size()
    countries_per_customer = crm.assign(c=crm["country"].str.strip().str.lower()).groupby("customer_id")["c"].nunique()
    check("customers with several versions", (versions > 1).sum() > 0, f"{(versions > 1).sum()} customers")
    check("customers who changed country", (countries_per_customer > 1).sum() > 0, f"{(countries_per_customer > 1).sum()} customers")

    # emails
    emails = crm["email"]
    null_emails = emails.isna().sum()
    malformed = (~emails.dropna().str.strip().str.match(VALID_EMAIL)).sum()
    untrimmed = (emails.dropna() != emails.dropna().str.strip().str.lower()).sum()
    check("null emails", null_emails > 0, null_emails)
    check("malformed emails", malformed > 0, malformed)
    check("emails needing trim/lowercase", untrimmed > 0, untrimmed)

    # inventory extremes
    on_hand = stock["quantity_on_hand"].astype(int)
    check("stockout days exist", (on_hand == 0).sum() > 0, f"{(on_hand == 0).sum():,} product-days")

    # web
    dup_events = events["event_id"].duplicated().sum()
    check("duplicate web events", dup_events > 0, dup_events)
    purchase_orders = set(events.loc[events["event_type"] == "purchase", "order_id"])
    web_orders = set(orders.loc[orders["channel"] == "web", "order_id"])
    check("every purchase event is a real web order", purchase_orders <= web_orders, f"{len(purchase_orders):,} purchases")
    return checks


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", type=Path, default=Path("data/raw"))
    args = parser.parse_args()

    results = run_checks(read_sources(args.data_dir))
    for name, passed, detail in results:
        print(f"{'PASS' if passed else 'FAIL'}  {name:<40} {detail}")
    failed = [name for name, passed, _ in results if not passed]
    if failed:
        sys.exit(f"\n{len(failed)} check(s) failed")
    print(f"\nall {len(results)} checks passed")


if __name__ == "__main__":
    main()
