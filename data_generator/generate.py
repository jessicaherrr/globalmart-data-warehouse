"""Generate synthetic extracts for GlobalMart's four source systems.

Everything is driven by one seed, so two runs with the same pinned library versions
produce byte-identical files. Output files (one per raw table):

    orders_db__orders.csv          one row per order status change (a CDC-style extract)
    orders_db__order_items.csv     order lines
    crm__customers_history.csv     every version of every CRM customer record
    inventory__products.csv        product catalog
    inventory__stock_levels.csv    end-of-day stock per product
    web__events.jsonl              website clickstream, one JSON event per line

The data is deliberately messy in the ways the brief asks for: country spelled differently
per system, four currencies, duplicate loads, late-arriving orders, status updates, customers
who move, and broken emails. check_output.py verifies that each of these actually shows up.
"""

from __future__ import annotations

import argparse
import json
import uuid
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from faker import Faker

SEED = 42
START_DATE = date(2024, 12, 1)
END_DATE = date(2026, 11, 30)
# The extracts are "taken" at the end of END_DATE. Anything that happens later is not in them.
EXTRACT_CUTOFF = datetime.combine(END_DATE, time(23, 59, 59))

N_CUSTOMERS = 10_000
N_PRODUCTS = 500
N_ORDERS = 50_000
N_WEB_EVENTS = 200_000

RATES_SEED = Path(__file__).resolve().parents[1] / "dbt" / "seeds" / "currency_rates.csv"
SITE = "https://shop.globalmart.example"


@dataclass(frozen=True)
class Country:
    code: str
    currency: str
    locale: str
    customer_share: float
    session_share: float  # differs from customer_share so conversion rates differ by country
    crm_spellings: tuple[str, ...]  # how CRM agents type the country; repeats act as weights
    iso3: str


COUNTRIES = [
    Country("US", "USD", "en_US", 0.38, 0.33, ("United States",) * 3 + ("USA", "United States of America"), "USA"),
    Country("GB", "GBP", "en_GB", 0.16, 0.15, ("United Kingdom",) * 2 + ("UK", "Great Britain"), "GBR"),
    Country("DE", "EUR", "de_DE", 0.14, 0.15, ("Germany", "Germany", "Deutschland"), "DEU"),
    Country("FR", "EUR", "fr_FR", 0.10, 0.12, ("France",), "FRA"),
    Country("JP", "JPY", "ja_JP", 0.10, 0.15, ("Japan",), "JPN"),
    Country("ES", "EUR", "es_ES", 0.07, 0.06, ("Spain", "Spain", "España"), "ESP"),
    Country("NL", "EUR", "nl_NL", 0.05, 0.04, ("Netherlands", "The Netherlands", "Holland"), "NLD"),
]
COUNTRY_BY_CODE = {c.code: c for c in COUNTRIES}
WAREHOUSE_COUNTRIES = ["US", "DE", "GB", "JP"]

# The checkout service wrote "UK" instead of "GB" until it was fixed on this date.
UK_CODE_FIXED_ON = datetime(2025, 6, 1)

CATEGORIES = {
    "Electronics": (0.16, (25, 900), {
        "Audio": ["Wireless Earbuds", "Bluetooth Speaker", "Noise-Cancelling Headphones"],
        "Computers": ["Mechanical Keyboard", "Laptop Stand", "Webcam", "USB-C Hub"],
        "Smart Home": ["Smart Plug", "Video Doorbell", "Smart Bulb Kit"],
    }),
    "Home & Kitchen": (0.16, (10, 300), {
        "Cookware": ["Cast Iron Skillet", "Chef Knife", "Nonstick Pan Set"],
        "Furniture": ["Floor Lamp", "Bookshelf", "Side Table"],
        "Appliances": ["Electric Kettle", "Air Fryer", "Coffee Grinder"],
    }),
    "Apparel": (0.18, (12, 150), {
        "Men": ["Merino Sweater", "Chino Trousers", "Rain Jacket"],
        "Women": ["Linen Dress", "Wool Coat", "Knit Cardigan"],
        "Shoes": ["Running Shoes", "Leather Sneakers", "Hiking Boots"],
    }),
    "Beauty": (0.10, (6, 80), {
        "Skincare": ["Face Serum", "Daily Moisturizer", "Sunscreen SPF50"],
        "Hair Care": ["Repair Shampoo", "Hair Oil", "Styling Cream"],
    }),
    "Sports & Outdoors": (0.12, (15, 400), {
        "Fitness": ["Yoga Mat", "Adjustable Dumbbells", "Resistance Bands"],
        "Camping": ["Two-Person Tent", "Sleeping Bag", "Camping Stove"],
        "Cycling": ["Bike Helmet", "Bike Light Set", "Cycling Gloves"],
    }),
    "Toys & Games": (0.10, (8, 120), {
        "Board Games": ["Strategy Board Game", "Party Card Game", "Puzzle 1000pc"],
        "Building Sets": ["Brick Building Set", "Marble Run", "Magnetic Tiles"],
    }),
    "Books": (0.10, (8, 45), {
        "Fiction": ["Mystery Novel", "Fantasy Novel", "Short Story Collection"],
        "Non-fiction": ["Cookbook", "Travel Guide", "Biography"],
    }),
    "Grocery": (0.08, (3, 40), {
        "Coffee & Tea": ["Whole Bean Coffee", "Green Tea Tin", "Cold Brew Pack"],
        "Pantry": ["Olive Oil", "Dark Chocolate Bar", "Granola"],
    }),
}
BRANDS = ["Northwind", "Altura", "Kestrel", "Brightline", "Monarch", "Solace", "Tidewater", "Everly", "Quill", "Fernwood"]
ADJECTIVES = ["Classic", "Pro", "Compact", "Essential", "Premium", "Everyday", "Lite", "Max"]

# Month-of-year demand multipliers per category. Unlisted months are 1.0.
CATEGORY_SEASONALITY = {
    "Electronics": {1: 0.85, 11: 1.7, 12: 1.5},
    "Home & Kitchen": {11: 1.3, 12: 1.25},
    "Apparel": {3: 1.15, 4: 1.15, 11: 1.35, 12: 1.3},
    "Beauty": {2: 1.15, 5: 1.1, 12: 1.4},
    "Sports & Outdoors": {1: 1.2, 5: 1.3, 6: 1.45, 7: 1.4, 8: 1.2, 12: 0.8},
    "Toys & Games": {1: 0.7, 11: 1.6, 12: 2.3},
    "Books": {8: 1.15, 9: 1.1, 12: 1.3},
    "Grocery": {12: 1.15},
}
OVERALL_MONTH_FACTOR = {1: 0.85, 2: 0.9, 11: 1.25, 12: 1.35}
WEEKDAY_FACTOR = [1.0, 0.95, 0.95, 1.0, 1.05, 1.1, 1.15]  # Monday first
MONTHLY_GROWTH = 1.03
# Share of orders per hour of day (UTC), evening-heavy.
HOUR_WEIGHTS = np.array([2, 1, 1, 1, 1, 1, 2, 3, 4, 5, 5, 5, 6, 6, 5, 5, 5, 6, 7, 8, 8, 7, 5, 3], dtype=float)

CHANNELS = (["app", "marketplace", "web"], [0.58, 0.37, 0.05])
TRAFFIC_SOURCES = (["google", "email", "facebook", "instagram", "affiliate"], [0.45, 0.18, 0.15, 0.12, 0.10])
SOURCE_MEDIUM = {"google": "cpc", "email": "email", "facebook": "social", "instagram": "social", "affiliate": "referral"}
DEVICES = (["mobile", "desktop", "tablet"], [0.52, 0.41, 0.07])


# ---------------------------------------------------------------------------- helpers


def day_range(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def black_friday(year: int) -> date:
    """Fourth Friday of November."""
    first = date(year, 11, 1)
    first_friday = first + timedelta(days=(4 - first.weekday()) % 7)
    return first_friday + timedelta(weeks=3)


def daily_demand_weights(days: list[date]) -> np.ndarray:
    """Relative order volume per day: growth, weekday pattern, season and promo spikes."""
    weights = []
    for d in days:
        months_in = (d.year - START_DATE.year) * 12 + d.month - START_DATE.month
        w = MONTHLY_GROWTH**months_in * WEEKDAY_FACTOR[d.weekday()] * OVERALL_MONTH_FACTOR.get(d.month, 1.0)
        bf = black_friday(d.year)
        if bf <= d <= bf + timedelta(days=3):  # Black Friday through Cyber Monday
            w *= 2.5
        elif d.month == 12 and d.day in (24, 25, 26):
            w *= 0.7
        elif d.month == 7 and d.day in (15, 16):  # summer sale
            w *= 1.6
        weights.append(w)
    arr = np.array(weights)
    return arr / arr.sum()


def random_timestamps(rng: np.random.Generator, days: list[date], weights: np.ndarray, n: int) -> list[datetime]:
    """Draw n timestamps: day by demand weight, hour by HOUR_WEIGHTS, then a random minute/second."""
    day_idx = rng.choice(len(days), size=n, p=weights)
    hours = rng.choice(24, size=n, p=HOUR_WEIGHTS / HOUR_WEIGHTS.sum())
    seconds = rng.integers(0, 3600, size=n)
    return [
        datetime.combine(days[i], time(int(h))) + timedelta(seconds=int(s))
        for i, h, s in zip(day_idx, hours, seconds)
    ]


def new_uuid(rng: np.random.Generator) -> str:
    return str(uuid.UUID(bytes=rng.bytes(16), version=4))


def fmt_ts(ts: datetime) -> str:
    return ts.strftime("%Y-%m-%d %H:%M:%S")


def load_rates() -> dict[tuple[str, str], float]:
    rates = pd.read_csv(RATES_SEED)
    return {(r.currency_code, r.rate_month[:7]): r.usd_per_unit for r in rates.itertuples()}


# ---------------------------------------------------------------------------- products


def generate_products(rng: np.random.Generator) -> pd.DataFrame:
    names = list(CATEGORIES)
    shares = np.array([CATEGORIES[c][0] for c in names])
    categories = rng.choice(names, size=N_PRODUCTS, p=shares / shares.sum())

    # 85% of the catalog exists from day one; the rest launches on the first of a later month.
    months = pd.date_range(START_DATE, END_DATE, freq="MS").date
    launched_on = np.where(rng.random(N_PRODUCTS) < 0.85, START_DATE, rng.choice(months[1:], size=N_PRODUCTS))

    rows = []
    for i, category in enumerate(categories):
        _, (low, high), subcats = CATEGORIES[category]
        subcategory = rng.choice(list(subcats))
        noun = rng.choice(subcats[subcategory])
        price = round(float(np.exp(rng.uniform(np.log(low), np.log(high)))), 2)
        warehouse = COUNTRY_BY_CODE[rng.choice(WAREHOUSE_COUNTRIES, p=[0.45, 0.25, 0.15, 0.15])]
        rows.append({
            "product_sku": f"SKU-{i + 1:05d}",
            "product_name": f"{rng.choice(BRANDS)} {rng.choice(ADJECTIVES)} {noun}",
            "category": category,
            "subcategory": subcategory,
            "list_price_usd": price,
            "unit_cost_usd": round(price * rng.uniform(0.45, 0.7), 2),
            "warehouse_country": warehouse.iso3,
            "launched_on": launched_on[i].isoformat(),
        })
    products = pd.DataFrame(rows)
    # Long-tail popularity: a few products sell a lot, most sell a little. Not exported.
    products["popularity"] = 1 / rng.permutation(np.arange(1, N_PRODUCTS + 1)) ** 0.9
    return products


# ---------------------------------------------------------------------------- customers


def messy_email(rng: np.random.Generator, email: str) -> str | None:
    """Return the email as a CRM agent might have typed it."""
    roll = rng.random()
    if roll < 0.03:
        return None
    if roll < 0.055:
        local, domain = email.split("@")
        broken = [
            f"{local}{domain}",            # missing @
            f"{local} at {domain}",        # spelled out
            f"{local}@{domain.split('.')[0]}",  # missing TLD
            f"{local}@@{domain}",          # double @
            f"{local} @{domain}",          # space inside
        ]
        return broken[rng.integers(len(broken))]
    if roll < 0.155:
        variants = [email.upper(), f"  {email}", f"{email} ", email.capitalize()]
        return variants[rng.integers(len(variants))]
    return email


def crm_country(rng: np.random.Generator, country: Country) -> str:
    spelling = rng.choice(country.crm_spellings)
    noise = rng.random()
    if noise < 0.03:
        return spelling.upper()
    if noise < 0.06:
        return f"{spelling.lower()} "
    return spelling


def address_fields(fakers: dict[str, Faker], country: Country) -> dict:
    fake = fakers[country.locale]
    return {
        "street_address": fake.street_address(),
        "city": fake.city(),
        "postal_code": fake.postcode(),
        "phone": fake.phone_number(),
    }


def generate_customers(
    rng: np.random.Generator, fakers: dict[str, Faker], days: list[date], weights: np.ndarray
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (crm history with one row per version, one row per customer with hidden attributes)."""
    countries = rng.choice(
        [c.code for c in COUNTRIES], size=N_CUSTOMERS, p=[c.customer_share for c in COUNTRIES]
    )
    # 30% signed up before the warehouse window starts; the rest follow the demand curve.
    pre_window_days = day_range(date(2022, 1, 1), START_DATE - timedelta(days=1))
    n_old = int(N_CUSTOMERS * 0.3)
    signups = random_timestamps(rng, pre_window_days, np.full(len(pre_window_days), 1 / len(pre_window_days)), n_old)
    signups += random_timestamps(rng, days[:-30], weights[:-30] / weights[:-30].sum(), N_CUSTOMERS - n_old)
    signups.sort()

    history, customers = [], []
    for i in range(N_CUSTOMERS):
        customer_id = f"C{i + 1:06d}"
        country = COUNTRY_BY_CODE[countries[i]]
        fake = fakers[country.locale]
        clean_email = fake.unique.free_email()
        version = {
            "customer_id": customer_id,
            "first_name": fake.first_name(),
            "last_name": fake.last_name(),
            "email": messy_email(rng, clean_email),
            **address_fields(fakers, country),
            "country": crm_country(rng, country),
            "marketing_opt_in": rng.choice(["Y", "N"], p=[0.55, 0.45]),
            "created_at": signups[i],
            "updated_at": signups[i],
        }
        if rng.random() < 0.05:
            version["phone"] = None
        versions = [version]
        country_timeline = [(signups[i], country.code)]

        # Later changes, each at a random point between signup and the extract cutoff.
        span = (EXTRACT_CUTOFF - signups[i]).total_seconds()
        changes = []
        if rng.random() < 0.10:
            changes.append("move_same_country")
        if rng.random() < 0.03:
            changes.append("move_country")
        if version["email"] != clean_email and rng.random() < 0.3:
            changes.append("fix_email")
        change_times = sorted(signups[i] + timedelta(seconds=float(rng.uniform(0.05, 1.0) * span)) for _ in changes)

        for change, at in zip(rng.permutation(changes), change_times):
            new = dict(versions[-1], updated_at=at)
            if change == "fix_email":
                new["email"] = clean_email
            else:
                if change == "move_country":
                    others = [c for c in COUNTRIES if c.code != country.code]
                    country = others[rng.integers(len(others))]
                    new["country"] = crm_country(rng, country)
                    country_timeline.append((at, country.code))
                new.update(address_fields(fakers, country))
            versions.append(new)

        history.extend(versions)
        customers.append({
            "customer_id": customer_id,
            "signup_at": signups[i],
            "propensity": rng.lognormal(0, 1.0),
            "country_timeline": country_timeline,
            "devices": [new_uuid(rng) for _ in range(rng.integers(1, 3))],
        })

    history_df = pd.DataFrame(history)
    for col in ("created_at", "updated_at"):
        history_df[col] = history_df[col].map(fmt_ts)
    return history_df, pd.DataFrame(customers)


def country_at(timeline: list[tuple[datetime, str]], ts: datetime) -> str:
    times = [t for t, _ in timeline]
    return timeline[max(bisect_right(times, ts) - 1, 0)][1]


# ---------------------------------------------------------------------------- orders


def pick_customers(rng: np.random.Generator, customers: pd.DataFrame, order_ts: list[datetime]) -> np.ndarray:
    """Pick a customer per order, weighted by propensity, among customers who had signed up by then."""
    signup = customers["signup_at"].to_numpy(dtype="datetime64[s]")
    cum_weight = customers["propensity"].cumsum().to_numpy()
    eligible = np.searchsorted(signup, np.array(order_ts, dtype="datetime64[s]"), side="right")
    draws = rng.random(len(order_ts)) * cum_weight[eligible - 1]
    return np.searchsorted(cum_weight, draws, side="right")


def product_probabilities(products: pd.DataFrame) -> dict[str, np.ndarray]:
    """Per month ("YYYY-MM"), the probability of each product appearing on an order line."""
    launched = pd.to_datetime(products["launched_on"]).dt.date.to_numpy()
    probs = {}
    for month_start in pd.date_range(START_DATE, END_DATE, freq="MS").date:
        season = products["category"].map(lambda c: CATEGORY_SEASONALITY[c].get(month_start.month, 1.0))
        w = products["popularity"].to_numpy() * season.to_numpy() * (launched <= month_start)
        probs[month_start.isoformat()[:7]] = w / w.sum()
    return probs


def status_changes(rng: np.random.Generator, placed_at: datetime) -> list[tuple[str, datetime]]:
    """The full lifecycle of one order. Changes after the extract cutoff are dropped later."""
    changes = [("placed", placed_at)]
    if rng.random() < 0.05:
        return changes + [("cancelled", placed_at + timedelta(hours=float(rng.uniform(1, 20))))]
    shipped = placed_at + timedelta(hours=float(rng.uniform(12, 72)))
    delivered = shipped + timedelta(days=float(rng.uniform(1, 6)))
    changes += [("shipped", shipped), ("delivered", delivered)]
    if rng.random() < 0.06:
        changes.append(("returned", delivered + timedelta(days=float(rng.uniform(3, 25)))))
    return changes


def generate_orders(
    rng: np.random.Generator,
    customers: pd.DataFrame,
    products: pd.DataFrame,
    days: list[date],
    weights: np.ndarray,
    rates: dict[tuple[str, str], float],
) -> tuple[pd.DataFrame, pd.DataFrame]:
    order_ts = sorted(random_timestamps(rng, days, weights, N_ORDERS))
    customer_idx = pick_customers(rng, customers, order_ts)
    channels = rng.choice(CHANNELS[0], size=N_ORDERS, p=CHANNELS[1])
    probs = product_probabilities(products)
    skus = products["product_sku"].to_numpy()
    prices = products.set_index("product_sku")["list_price_usd"]

    customer_records = customers.to_dict("records")

    order_rows, item_rows = [], []
    for n, (placed_at, c_idx, channel) in enumerate(zip(order_ts, customer_idx, channels)):
        order_id = f"GM{1_000_001 + n}"
        customer = customer_records[c_idx]
        country = COUNTRY_BY_CODE[country_at(customer["country_timeline"], placed_at)]
        ship_country = "UK" if country.code == "GB" and placed_at < UK_CODE_FIXED_ON else country.code
        month = placed_at.strftime("%Y-%m")

        # Marketplace partner feeds sometimes deliver whole orders days late.
        arrives_late = channel == "marketplace" and rng.random() < 0.08
        available_from = placed_at + timedelta(days=float(rng.uniform(2, 6))) if arrives_late else placed_at

        def extracted(at: datetime) -> datetime:
            return max(at, available_from) + timedelta(minutes=float(rng.uniform(2, 90)))

        for status, at in status_changes(rng, placed_at):
            extracted_at = extracted(at)
            if extracted_at > EXTRACT_CUTOFF:
                break
            order_rows.append({
                "order_id": order_id,
                "customer_id": customer["customer_id"],
                "order_ts": fmt_ts(placed_at),
                "order_status": status,
                "channel": channel,
                "ship_country": ship_country,
                "currency_code": country.currency,
                "updated_at": fmt_ts(at),
                "_extracted_at": fmt_ts(extracted_at),
            })
            if status == "placed":
                placed_extracted_at = extracted_at
        if not order_rows or order_rows[-1]["order_id"] != order_id:
            continue  # the order had not reached the warehouse by the cutoff

        n_lines = min(1 + rng.poisson(0.8), 6)
        line_skus = list(dict.fromkeys(rng.choice(skus, size=n_lines, p=probs[month])))
        for line_number, sku in enumerate(line_skus, start=1):
            quantity = int(rng.choice([1, 2, 3, 4, 5], p=[0.75, 0.17, 0.06, 0.015, 0.005]))
            decimals = 0 if country.currency == "JPY" else 2  # yen has no minor unit
            unit_price = round(prices[sku] / rates[(country.currency, month)], decimals)
            discount = None
            if rng.random() < 0.12:
                pct = rng.choice([0.05, 0.10, 0.15, 0.20, 0.25])
                discount = round(quantity * unit_price * pct, decimals)
            item_rows.append({
                "order_item_id": f"{order_id}-{line_number}",
                "order_id": order_id,
                "line_number": line_number,
                "product_sku": sku,
                "quantity": quantity,
                "unit_price": unit_price,
                "discount_amount": discount,
                "_extracted_at": fmt_ts(placed_extracted_at),
            })

    orders = pd.DataFrame(order_rows)
    items = pd.DataFrame(item_rows)
    return add_duplicate_loads(rng, orders, items)


def add_duplicate_loads(
    rng: np.random.Generator, orders: pd.DataFrame, items: pd.DataFrame
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Simulate a retried extract: for 1.5% of orders the placed row and its lines arrive twice."""
    order_ids = orders["order_id"].unique()
    retried = set(rng.choice(order_ids, size=int(len(order_ids) * 0.015), replace=False))
    dup_orders = orders[orders["order_id"].isin(retried) & (orders["order_status"] == "placed")]
    dup_items = items[items["order_id"].isin(retried)]
    orders = pd.concat([orders, dup_orders]).sort_values(["_extracted_at", "order_id"], kind="stable")
    items = pd.concat([items, dup_items]).sort_values(["_extracted_at", "order_item_id"], kind="stable")
    return orders.reset_index(drop=True), items.reset_index(drop=True)


# ---------------------------------------------------------------------------- inventory


def generate_stock_levels(rng: np.random.Generator, products: pd.DataFrame, orders: pd.DataFrame,
                          items: pd.DataFrame) -> pd.DataFrame:
    """Simulate end-of-day stock per product with a reorder-point policy.

    Most products are stocked sensibly. About 8% have a reorder point set too low (they run
    out regularly) and about 7% were bought in far too large quantities (overstock).
    """
    days = day_range(START_DATE, END_DATE)
    latest = orders.drop_duplicates().sort_values("updated_at").groupby("order_id").last()
    shipped_ids = latest.index[latest["order_status"] != "cancelled"]
    lines = items.drop_duplicates()
    lines = lines[lines["order_id"].isin(shipped_ids)].merge(
        latest[["order_ts"]], left_on="order_id", right_index=True
    )
    lines["day"] = pd.to_datetime(lines["order_ts"]).dt.date
    sku_pos = {sku: i for i, sku in enumerate(products["product_sku"])}
    day_pos = {d: i for i, d in enumerate(days)}
    sold = np.zeros((len(days), len(products)))
    np.add.at(sold, (lines["day"].map(day_pos).to_numpy(), lines["product_sku"].map(sku_pos).to_numpy()),
              lines["quantity"].to_numpy())

    launched = pd.to_datetime(products["launched_on"]).dt.date.to_numpy()
    active_days = np.array([(END_DATE - d).days + 1 for d in launched])
    avg_daily = np.maximum(sold.sum(axis=0) / active_days, 0.05)
    profile = rng.choice(["normal", "understocked", "overstocked"], size=len(products), p=[0.85, 0.08, 0.07])
    lead_time = rng.integers(5, 22, size=len(products))
    safety_factor = np.where(profile == "understocked", 0.4, 1.5)
    cover_days = np.where(profile == "overstocked", 270, 45)

    on_hand = np.ceil(avg_daily * (lead_time * safety_factor + cover_days)).astype(int)
    on_order = np.zeros(len(products), dtype=int)
    arrival_day = np.full(len(products), -1)
    rows = []
    for t, d in enumerate(days):
        # The inventory system recalculates reorder settings daily from the last 28 days of
        # sales, so it follows growth and seasonal peaks instead of a fixed average.
        recent = np.maximum(sold[max(0, t - 28):t].mean(axis=0), 0.05) if t >= 7 else avg_daily
        reorder_point = np.ceil(recent * lead_time * safety_factor).astype(int)
        order_qty = np.ceil(recent * cover_days).astype(int)

        arriving = arrival_day == t
        on_hand = on_hand + np.where(arriving, on_order, 0)
        on_order = np.where(arriving, 0, on_order)
        on_hand = np.maximum(on_hand - sold[t].astype(int), 0)
        needs_po = (on_hand <= reorder_point) & (on_order == 0)
        on_order = np.where(needs_po, order_qty, on_order)
        arrival_day = np.where(needs_po, t + lead_time, arrival_day)
        live = launched <= d
        rows.append(pd.DataFrame({
            "snapshot_date": d.isoformat(),
            "product_sku": products["product_sku"].to_numpy()[live],
            "quantity_on_hand": on_hand[live],
            "quantity_on_order": on_order[live],
            "reorder_point": reorder_point[live],
        }))
    return pd.concat(rows, ignore_index=True)


# ---------------------------------------------------------------------------- web events


def landing_url(rng: np.random.Generator, products: pd.DataFrame) -> str:
    if rng.random() < 0.5:
        path = "/"
    else:
        category = rng.choice(list(CATEGORIES))
        path = "/c/" + category.lower().replace(" & ", "-").replace(" ", "-")
    if rng.random() < 0.6:
        source = rng.choice(TRAFFIC_SOURCES[0], p=TRAFFIC_SOURCES[1])
        path += f"?utm_source={source}&utm_medium={SOURCE_MEDIUM[source]}"
    return SITE + path


def session_events(
    rng: np.random.Generator,
    products: pd.DataFrame,
    order: dict | None,
) -> list[tuple[str, str, str | None]]:
    """(event_type, page_url, product_sku) in order. Converting sessions end in a purchase."""
    skus = products["product_sku"].to_numpy()
    events = [("page_view", landing_url(rng, products), None)]
    if order is None and rng.random() < 0.42:
        return events  # bounce
    for _ in range(rng.integers(0, 3)):
        events.append(("page_view", SITE + "/c/" + rng.choice(["new", "sale", "bestsellers"]), None))
    browsed = list(rng.choice(skus, size=rng.poisson(2), replace=False))
    bought = order["skus"] if order else []
    for sku in browsed + bought:
        events.append(("product_view", f"{SITE}/p/{sku}", sku))
    carted = bought if order else [s for s in browsed if rng.random() < 0.18]
    for sku in carted:
        events.append(("add_to_cart", f"{SITE}/p/{sku}", sku))
    if order or (carted and rng.random() < 0.3):
        events.append(("checkout_start", SITE + "/checkout", None))
    if order:
        events.append(("purchase", SITE + "/checkout/confirmation", None))
    return events


def build_session(
    rng: np.random.Generator,
    products: pd.DataFrame,
    anonymous_id: str,
    customer_id: str | None,
    country_code: str,
    start_or_end: datetime,
    order: dict | None = None,
) -> list[dict]:
    steps = session_events(rng, products, order)
    gaps = np.minimum(rng.exponential(70, size=len(steps)), 1200)  # seconds, capped at 20 minutes
    offsets = np.concatenate([[0], np.cumsum(gaps[1:])])
    # Converting sessions are anchored so the purchase lands exactly on the order timestamp.
    start = start_or_end - timedelta(seconds=float(offsets[-1])) if order else start_or_end
    logged_in = customer_id is not None and (order is not None or rng.random() < 0.5)
    device = rng.choice(DEVICES[0], p=DEVICES[1])
    events = []
    for (event_type, url, sku), offset in zip(steps, offsets):
        ts = start + timedelta(seconds=float(offset), milliseconds=int(rng.integers(0, 1000)))
        events.append({
            "event_id": new_uuid(rng),
            "anonymous_id": anonymous_id,
            "customer_id": customer_id if logged_in or event_type == "purchase" else None,
            "event_type": event_type,
            "event_ts": ts.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
            "page_url": url,
            "product_sku": sku,
            "order_id": order["order_id"] if event_type == "purchase" else None,
            "context": {"device_type": device, "geo_country": country_code.lower()},
        })
    return events


def generate_web_events(
    rng: np.random.Generator,
    customers: pd.DataFrame,
    products: pd.DataFrame,
    orders: pd.DataFrame,
    items: pd.DataFrame,
    days: list[date],
    weights: np.ndarray,
) -> list[dict]:
    events: list[dict] = []
    devices = customers.set_index("customer_id")["devices"]

    # One converting session per web order.
    web_orders = orders[(orders["channel"] == "web") & (orders["order_status"] == "placed")].drop_duplicates()
    skus_by_order = items.drop_duplicates().groupby("order_id")["product_sku"].apply(list)
    for o in web_orders.itertuples():
        country = "GB" if o.ship_country == "UK" else o.ship_country
        anon = rng.choice(devices[o.customer_id])
        order = {"order_id": o.order_id, "skus": skus_by_order[o.order_id]}
        events += build_session(rng, products, anon, o.customer_id, country,
                                datetime.fromisoformat(o.order_ts), order)

    # Browsing sessions fill the rest of the event budget. 30% come from known customers.
    n_duplicates = int(N_WEB_EVENTS * 0.005)
    anonymous_pool = [new_uuid(rng) for _ in range(30_000)]
    session_countries = ([c.code for c in COUNTRIES], [c.session_share for c in COUNTRIES])
    customer_records = customers.to_dict("records")
    # More start times than needed; the loop stops once the event budget is used up.
    session_starts = iter(random_timestamps(rng, days, weights, N_WEB_EVENTS))
    while len(events) < N_WEB_EVENTS - n_duplicates:
        start = next(session_starts)
        if rng.random() < 0.3:
            customer = customer_records[rng.integers(len(customer_records))]
            if customer["signup_at"] > start:
                continue
            anon, customer_id = rng.choice(customer["devices"]), customer["customer_id"]
            country = country_at(customer["country_timeline"], start)
        else:
            anon, customer_id = anonymous_pool[rng.integers(len(anonymous_pool))], None
            country = rng.choice(session_countries[0], p=session_countries[1])
        events += build_session(rng, products, anon, customer_id, country, start)
    events = events[: N_WEB_EVENTS - n_duplicates]

    # At-least-once delivery from the tracking pipeline: some events arrive twice.
    dup_idx = rng.choice(len(events), size=n_duplicates, replace=False)
    events += [events[i] for i in dup_idx]
    events = [e for e in events if e["event_ts"] <= EXTRACT_CUTOFF.strftime("%Y-%m-%dT%H:%M:%S.999Z")]
    events.sort(key=lambda e: e["event_ts"])
    return events


# ---------------------------------------------------------------------------- main


def write_outputs(out: Path, tables: dict[str, pd.DataFrame], web_events: list[dict]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for name, df in tables.items():
        df.to_csv(out / f"{name}.csv", index=False)
        print(f"  {name}.csv: {len(df):,} rows")
    with open(out / "web__events.jsonl", "w", encoding="utf-8") as f:
        for event in web_events:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")
    print(f"  web__events.jsonl: {len(web_events):,} rows")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=Path("data/raw"))
    args = parser.parse_args()

    rng = np.random.default_rng(SEED)
    Faker.seed(SEED)
    fakers = {c.locale: Faker(c.locale) for c in COUNTRIES}
    days = day_range(START_DATE, END_DATE)
    weights = daily_demand_weights(days)

    print("generating products, customers, orders, inventory and web events...")
    products = generate_products(rng)
    crm_history, customers = generate_customers(rng, fakers, days, weights)
    orders, items = generate_orders(rng, customers, products, days, weights, load_rates())
    stock = generate_stock_levels(rng, products, orders, items)
    web_events = generate_web_events(rng, customers, products, orders, items, days, weights)

    write_outputs(args.out, {
        "orders_db__orders": orders,
        "orders_db__order_items": items,
        "crm__customers_history": crm_history,
        "inventory__products": products.drop(columns="popularity"),
        "inventory__stock_levels": stock,
    }, web_events)


if __name__ == "__main__":
    main()
