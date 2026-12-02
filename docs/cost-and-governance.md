# Cost and governance

## What this costs

Nothing, at this volume. The project runs in a billing-enabled project inside BigQuery's free tier: 1 TiB of query processing and 10 GiB of storage a month. (Why not the sandbox: see [architecture.md](architecture.md#free-tier-not-sandbox).)

| Item | Size or usage | Against the free tier |
|---|---|---|
| Storage, all datasets | about 200 MB (raw ~110 MB, marts ~80 MB, staging is views) | 2% of 10 GiB |
| Loading raw | load jobs | free, not counted |
| One full `dbt build` | 1.6 GB billed, 436 MB actually read (measured); 1.3 GB of it is the 10 MB minimum on 103 test queries | about 680 builds a month |
| Dashboard | cached for an hour per filter combination | negligible |
| `make forecast` / `make backtest` | 42 MB / 31 MB billed (measured) | well under 1 cent per run |

On the last row: `CREATE MODEL` for time series is billed at its own rate (listed at $312.50 per TiB when I checked, but confirm on the pricing page), and the bytes are multiplied by the number of candidate models auto-ARIMA tries. That is why `forecast_demand.sql` first writes a 192-row training table and trains on that instead of on `fct_sales`, and why it keeps `auto_arima_max_order` at 2 (6 candidates per series, 12 if the series needs differencing). On the first real run each `CREATE MODEL` read 0.06 MB and was billed the 10 MB minimum, about $0.003 at that rate. `ml/run_sql.py` prints the bytes billed after each run.

## Partitioning and clustering

All three facts are partitioned by month and clustered on their most common filters. To show the effect, take the most common report query: net revenue for Germany in June 2026. It reads 4 columns of `fct_sales` (`order_date`, `country_code`, `net_revenue_usd`, `counts_toward_revenue`). I ran it on BigQuery with the query cache off, against the real table and two temporary copies (one not partitioned, one partitioned but not clustered). All three returned the same revenue:

| `fct_sales` layout | Bytes read, today (88,740 lines) | Billed today | Bytes read at 1,000x volume | Cost per query at 1,000x |
|---|---|---|---|---|
| Not partitioned | 2.57 MB | 10 MB | 2.57 GB | $0.0146 |
| Partitioned by month | 0.12 MB | 10 MB | 116 MB | $0.00066 |
| Partitioned + clustered by country | 0.12 MB | 10 MB | ~16 MB, estimated | ~$0.00009 |

(The 1,000x columns scale the measured bytes, at the on-demand price of $6.25 per TiB. `select *` on the whole table reads 29.2 MB today.)

At today's volume, partitioning saves nothing: BigQuery bills at least 10 MB (10 MiB) per table a query touches, and every variant reads less than that. The layout only pays off at production volume. At 1,000x, which is about 90 million order lines over two years, a dashboard running 2,000 of these queries a month reads about 5.1 TB without partitioning (around $23 after the free tier) and about 232 GB with it (inside the free tier). That difference is the reason to set the layout now, while the table is small enough to rebuild in seconds.

Clustering saved nothing in the measurement, and I expected the opposite before I ran it. Clustering skips whole storage blocks, and a month of `fct_sales` is about 120 KB, which BigQuery keeps in a single block, so there is nothing to skip. At 1,000x a month would be about 120 MB over many blocks, and a one-country query could skip most of them. That last row is an estimate: Germany is 14% of June's rows, and I can't measure it at this size. A dry run (`bq query --dry_run`) reports bytes after partition pruning but before clustering, so at scale it shows an upper bound; here the dry run and the real job both read 0.116 MB.

## Cost guards

- **`maximum_bytes_billed` = 1 GB** in the dbt profile, in `ml/run_sql.py` and in the dashboard. A query that would scan more fails instead of billing. This is the only hard stop; everything else is an alert or a habit.
- **Budget alert** in Terraform (optional, needs a billing account ID): emails at 50% and 100% of a monthly amount, $5 by default. Budgets alert, they don't stop spending.
- **Staging is views**, so it costs no storage, and incremental `fct_sales` touches about 14k rows per run instead of 88k.
- **The dashboard caches query results** for an hour and every query filters on the partition column.

Things I'd add in production: `require_partition_filter = true` on `fct_sales` so an unfiltered query is rejected outright (I left it off here because dbt's generic tests scan without a date filter), a custom daily query quota per user, and a scheduled query on `INFORMATION_SCHEMA.JOBS` that reports bytes billed per user and per service account.

## PII handling

| Field | raw | staging and later | Why |
|---|---|---|---|
| email | as typed in the CRM | salted SHA-256 of trimmed, lower-cased value; null if invalid | lets analysts count and join distinct customers without seeing addresses |
| phone | as typed | salted SHA-256 of the digits; null if under 7 digits | same |
| first and last name, street address, postal code | as typed | not selected | no downstream use, so it doesn't leave raw |
| city, country | as typed | kept, country mapped to ISO code | needed for geography reporting |
| email domain | part of email | kept for valid emails | useful (consumer vs business mail) and not identifying alone |
| customer_id, anonymous_id | as sent | kept | pseudonymous ids; still personal data under GDPR |

Hashing happens in staging (`macros/hash_pii.sql`), and the customer snapshot reads from staging, so neither the history table nor the marts ever hold a raw email. Invalid emails get a null hash rather than a hash of garbage, which would look like a real customer key.

Two limits I'd fix in production. First, the salt comes from the `DBT_PII_HASH_SALT` environment variable, so it ends up in the compiled SQL in `dbt/target` and in BigQuery's job history, where anyone who can list jobs can read it. In production I'd use BigQuery's deterministic AEAD encryption with a keyset wrapped by Cloud KMS: the same joinability, the key never appears in query text, and authorized users can decrypt when there's a legal reason to. Second, salted hashing is pseudonymization, not anonymization. Under GDPR the hashed data is still personal data, and the controls below still apply to it.

## Access control

Terraform creates one dataset per layer and grants access per dataset, not per table:

| Identity | raw | seeds, staging, intermediate, snapshots | marts, ml |
|---|---|---|---|
| `globalmart-pipeline` (loader, dbt, ML) | read/write | read/write | read/write |
| `globalmart-dashboard` (Streamlit) | none | none | read |

Both accounts get `bigquery.jobUser` at project level, which only lets them run jobs. An analyst would get the same grants as the dashboard. Datasets carry a `contains_pii` label, so the raw dataset is easy to find in an audit. For local runs I'd use `gcloud auth application-default login --impersonate-service-account=...` rather than downloading a key file.

## Policy tags and dynamic data masking (production)

Dataset-level IAM is all-or-nothing: whoever can read `globalmart_raw` sees every email. In production I'd add column-level control on the raw PII columns:

1. Create a policy tag taxonomy (managed through Dataplex, formerly Data Catalog), for example `globalmart-pii`, with a `pii_high` policy tag for email, phone, names and street address, and a `pii_low` tag for city and postal code. Turn on access control enforcement for the taxonomy.
2. Attach the tags to the raw columns. dbt-bigquery can do this from YAML (`policy_tags` on a column) for tables dbt builds, so tags are reapplied on every rebuild instead of being lost. For raw tables, the loader would set them in the table schema.
3. Grant **Fine-Grained Reader** on `pii_high` only to the small group that needs real values, such as customer support tooling. Everyone else querying a tagged column gets an access-denied error, even with dataset access.
4. Add **data policies** for dynamic masking so other users get a masked value instead of an error: a SHA-256 rule for email (analysts can still count distinct values) and "nullify" or "last four characters" for phone. Grant **Masked Reader** to the analyst group.

Masking happens at query time, so one table serves everyone and there are no masked copies to keep in sync. It's not available with every reservation edition, so if GlobalMart moved from on-demand pricing to slot reservations I'd check the edition first. A column can carry only one policy tag, which is why the taxonomy has a small number of levels rather than one tag per field.

## Right to erasure

The SCD2 history makes deletion a multi-table job. For a GDPR erasure request I'd run, for the customer's `customer_id`:

1. Delete the customer from the CRM, so the next export no longer contains them.
2. Delete their rows from `globalmart_raw.crm__customers` and from `snap_customers`. A snapshot never forgets on its own; with `hard_deletes: ignore` it keeps the last version forever.
3. Keep sales facts but break the link: set `customer_id` to a fixed "erased" placeholder and point `customer_key` at a matching placeholder row in `dim_customer`, so revenue totals don't change.
4. Remember time travel and fail-safe: deleted rows stay recoverable for up to 7 + 7 days, which needs to be stated in the retention policy.

None of this is automated in the project. In production it would be a tested dbt operation run from a ticket.

## Data quality

About 100 dbt tests run inside `dbt build`, so a failing test stops the models downstream of it. The ones I'd point to in a review:

- `not_null` on every staged `country_code`: a new country spelling in any source fails the build instead of silently dropping revenue from reports.
- `assert_every_order_line_converts_to_usd`: catches a missing FX rate for a new month or currency.
- `not_negative` on revenue, quantity and stock columns.
- `assert_no_orphan_facts`: every foreign key in all three facts exists in its dimension, plus every web purchase exists as an order.
- `assert_customer_versions_do_not_overlap` and `assert_fct_sales_reconciles_to_order_lines`: protect the SCD2 range join and the incremental merge from duplicating or losing lines.
- Relationship tests across systems: order lines point at real orders and products, and web purchase events point at real orders in the orders database.

Source freshness thresholds are defined in `_sources.yml` (24 hours for the databases, 6 for clickstream) and run with `dbt source freshness`. They aren't part of `dbt build`, because the generated data is static and would always be stale.
