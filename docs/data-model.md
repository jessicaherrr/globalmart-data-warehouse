# Data model

The marts are a star schema: three fact tables at different grains sharing four dimensions. Why a star schema and not one wide table is in [ADR 003](decisions/003-star-schema.md).

```mermaid
erDiagram
    DIM_DATE ||--o{ FCT_SALES : "order_date"
    DIM_DATE ||--o{ FCT_INVENTORY_DAILY : "snapshot_date"
    DIM_DATE ||--o{ FCT_WEB_SESSIONS : "session_date"
    DIM_GEOGRAPHY ||--o{ FCT_SALES : "country_code"
    DIM_GEOGRAPHY ||--o{ FCT_WEB_SESSIONS : "country_code"
    DIM_GEOGRAPHY ||--o{ DIM_CUSTOMER : "country_code"
    DIM_PRODUCT ||--o{ FCT_SALES : "product_key"
    DIM_PRODUCT ||--o{ FCT_INVENTORY_DAILY : "product_key"
    DIM_CUSTOMER ||--o{ FCT_SALES : "customer_key"

    FCT_SALES {
        string order_line_id PK
        string order_id
        date order_date FK
        string customer_key FK
        string product_key FK
        string country_code FK
        string product_category
        string order_status
        bool counts_toward_revenue
        int quantity
        numeric net_amount_local
        numeric fx_rate_to_usd
        numeric net_revenue_usd
    }
    FCT_INVENTORY_DAILY {
        date snapshot_date PK
        string product_key PK
        int quantity_on_hand
        int units_sold
        float days_of_cover
        string stock_status
    }
    FCT_WEB_SESSIONS {
        string session_id PK
        date session_date FK
        string country_code FK
        string traffic_source
        int event_count
        bool has_purchase
        string order_id
    }
    DIM_CUSTOMER {
        string customer_key PK
        string customer_id
        string email_hash
        string country_code FK
        timestamp valid_from
        timestamp valid_to
        bool is_current
    }
    DIM_PRODUCT {
        string product_key PK
        string product_sku
        string category
        numeric list_price_usd
    }
    DIM_GEOGRAPHY {
        string country_code PK
        string country_name
        string region
        string currency_code
    }
    DIM_DATE {
        date date_day PK
        int calendar_year
        date month_start
        bool is_weekend
    }
```

## Grain and keys

| Table | One row per | Primary key | Rows (generated data) | Partition / cluster |
|---|---|---|---|---|
| `fct_sales` | order line | `order_line_id` | 88,740 | month of `order_date` / `country_code`, `product_category` |
| `fct_inventory_daily` | product per day | `product_sku` + `snapshot_date` | 334,418 | month of `snapshot_date` / `product_category`, `product_sku` |
| `fct_web_sessions` | website session | `session_id` | 61,007 | month of `session_date` / `country_code`, `traffic_source` |
| `dim_customer` | customer version (SCD2) | `customer_key` | ~11,300 for 10,000 customers | none |
| `dim_product` | product | `product_key` | 500 | none |
| `dim_geography` | country | `country_code` | 7 | none |
| `dim_date` | day, 2022 to 2027 | `date_day` | 2,191 | none |

I picked order line as the sales grain because category and product questions need it, and order-level numbers (order count, average order value) are easy to get back with `count(distinct order_id)`. Going the other way, from an order-level table to products, is impossible.

**Keys.** `product_key` is an md5 hash of the SKU, so facts compute it themselves instead of joining the dimension during the build. `customer_key` is dbt's `dbt_scd_id`, one per customer version. Country and date use their natural values: an ISO code and a DATE are stable, readable, and join as cheaply as an integer in BigQuery, so a surrogate would add a lookup and nothing else. `fct_sales` also keeps `customer_id`, which lets an analyst group by customer or join to the current version without writing the range join.

**Denormalized on purpose.** `product_category` is copied into `fct_sales` and `fct_inventory_daily`. BigQuery can only cluster on a table's own columns, and category is the most common filter after date and country. The copy is current-category only, the same as `dim_product`.

## Customers: SCD type 2

A customer who moves from Germany to France keeps their German orders in German revenue. `fct_sales` gets the right customer version with a range join:

```sql
on order_lines.customer_id = customers.customer_id
and order_lines.ordered_at >= customers.valid_from
and order_lines.ordered_at < customers.valid_to
```

`valid_to` is `9999-12-31` for current rows rather than null, so the join needs no `coalesce`. The first captured version of each customer is stretched back to their signup date. Two tests protect this: versions of one customer may not overlap (or an order would match twice), and `fct_sales` must reconcile to its source lines (catches any fan-out). Trade-offs are in [ADR 004](decisions/004-scd2-for-customers.md).

## Sales: incremental with a lookback window

`fct_sales` is an incremental `merge` on `order_line_id`. Each run takes the newest `order_updated_at` already in the table, goes back 7 days (`order_lookback_days`), and reprocesses every order that changed after that point. That window handles both messy cases in the orders extract:

- **Status updates.** An order placed in March and returned in April gets a new `updated_at` in April, falls inside the window, and the merge overwrites its rows.
- **Late arrivals.** About 8% of marketplace orders reach the warehouse 2 to 6 days after they were placed. By then, newer orders have already moved the watermark past them. I simulated two years of daily runs against the generated extract: a plain `updated_at > max(updated_at)` filter would have skipped **1,485 orders**. The 7-day window misses none.

An order more than 7 days late would still be missed. The fix is a periodic `dbt build --full-refresh --select fct_sales`, which costs one scan of the raw order tables, a few tens of MB today. I chose a fixed window over filtering on load time because load time resets on every full reload of raw, which would make every run a full rebuild.

The merge reads the whole target table to find matches. At this size that doesn't matter. At production size I'd add `incremental_predicates` to limit the target scan to recent partitions; the catch is that returns arrive up to about 35 days after the order, so the predicate would need to reach that far back.

## Web sessions

The tracker sends events without a session id, so `int_web_events__sessionized` builds sessions: a gap of 30 minutes or more between two events from the same browser starts a new one. The session id is a hash of the browser id and the session's first event time rather than a running counter, so it doesn't change if older events are reprocessed. Country, device and traffic source come from the landing event. Conversion rate is sessions with a purchase divided by all sessions, about 4.1% overall, ranging from 3.0% (Japan) to 4.7% (US).

`fct_web_sessions` is rebuilt in full on each run. Incremental sessionization is harder than it looks, because a session can straddle the incremental boundary. At 200k events a full rebuild takes seconds, so I left it.

## Inventory

`fct_inventory_daily` joins end-of-day stock to units sold and computes a 28-day trailing average demand, days of cover, and a status: `out_of_stock`, `stockout_risk` (under 7 days of cover), `overstock` (over 120 days, or no sales in 28 days with stock on hand) or `healthy`. Both thresholds are dbt vars. On the last day of the generated data, 48 products are out of stock, 44 are at risk and 77 are overstocked, out of 500.

## Partitioning

Facts are partitioned by **month**, not day. With this data a daily partition of `fct_sales` would hold about 120 rows (40 KB), and BigQuery's guidance is that partitions far below ~10 GB mostly add metadata overhead. Monthly partitions still prune well for the reporting pattern here (a month or a quarter at a time). At production volume I'd switch `fct_sales` to daily, which is a one-word change to `granularity`. The bytes-scanned comparison is in [cost-and-governance.md](cost-and-governance.md#partitioning-and-clustering).
