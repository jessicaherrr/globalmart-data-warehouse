# Findings from the first BigQuery run

I ran the whole pipeline against a real BigQuery project (US multi-region, billing enabled, free tier) on 2026-12-02, one make target at a time: `infra`, `history`, `load`, `build`, `forecast`, `backtest`. Versions: dbt-core 1.12.8, dbt-bigquery 1.12.4, Terraform 1.17.3, generator seed 42.

Every target passed on its first run and no code changes were needed. Before the run I had flagged three places most likely to break, because my local checks ran on DuckDB rather than BigQuery. All three worked:

- **Web event timestamps.** `safe.parse_timestamp` in `stg_web__events` parsed all 199,000 deduplicated events; none came out null.
- **The YAML snapshot config.** `snap_customers` landed in `globalmart_snapshots`, and rerunning it with no new CRM data adds 0 rows.
- **The ARIMA_PLUS options.** Both models trained with the options as written.

## What got built

| Step | Result |
|---|---|
| `make infra` | 22 resources: 7 datasets, 2 service accounts, 11 IAM bindings, 2 APIs |
| `make history` | 7 quarterly CRM exports; the snapshot reached 10,147 versions for 9,257 customers by 2026-08-31 |
| `make load` | raw row counts identical to the generator output (148,930 order rows, 200,000 events, ...) |
| `make build` | 121 nodes, all passed: 3 seeds, 1 snapshot, 16 models, 101 tests |
| `make forecast` | 8 category models, 24 forecast rows (Dec 2026 to Feb 2027) |
| `make backtest` | ARIMA 16.7% MAPE, seasonal-naive 28.7% |

The marts match the local DuckDB run exactly:

| Table | Rows |
|---|---|
| `fct_sales` | 88,740 |
| `fct_inventory_daily` | 334,418 |
| `fct_web_sessions` | 61,007 (2,518 with a purchase, 4.13% conversion) |
| `dim_customer` | 11,297 versions; 1,266 customers have more than one |

## The incremental merge

The first `make build` creates `fct_sales` from scratch, so it never exercises the `merge`. To test the merge separately I loaded raw as of 2026-09-30 and rebuilt `fct_sales` with `--full-refresh` (76.8k rows). Then I loaded everything and ran it incrementally: the merge processed 14.0k rows. I compared that table with a fresh full rebuild using `except distinct` in both directions, leaving out the `dbt_updated_at` audit column. Both had 88,740 rows and **0 rows differed**.

A routine rerun with no new data merges 3.8k rows. Those are the orders whose `updated_at` falls inside the 7-day lookback window, reprocessed on purpose.

The 1,485 orders that a lookback-free watermark would miss come from a local simulation of two years of daily runs. I didn't repeat that on BigQuery, because it would take about 700 load-and-merge cycles.

## The forecast

| Category | ARIMA MAPE | Seasonal-naive MAPE |
|---|---|---|
| All categories | **16.7%** | 28.7% |
| Apparel | 16.0% | 24.2% |
| Beauty | 7.2% | 27.6% |
| Books | 8.6% | 54.9% |
| Electronics | 19.1% | 32.8% |
| Grocery | 10.2% | 15.2% |
| Home & Kitchen | 21.7% | 24.5% |
| Sports & Outdoors | 16.5% | 20.9% |
| Toys & Games | 34.3% | 29.6% |

The holdout is September to November 2026. ARIMA beats the baseline in 7 of 8 categories. The seasonal-naive figure is the same as in the local run, which confirms both runs scored the same holdout data.

There's a catch, and it's the first thing I'd mention if asked about this number. The backtest model trains on 21 months, less than two yearly cycles, and `ML.ARIMA_EVALUATE` shows it found **no seasonality in any category**. So the 16.7% is the score of a trend-only model. It wins because the data grows about 3% a month and same-month-last-year ignores that growth: Books runs about twice last year's level. It loses on Toys & Games because a flat forecast of 850 units can't follow the November peak of 2,169.

The production model in `make forecast` trains on all 24 months, and it does detect yearly seasonality in Apparel, Electronics, Home & Kitchen, Sports & Outdoors and Toys & Games. I can't backtest that model properly yet. A fair test needs a holdout with at least 24 months of training data in front of it, which means about another quarter of history. Until then, 16.7% measures a simpler model than the one the dashboard shows.

## Cost

| What | Billed | Actually read |
|---|---|---|
| One full `dbt build` (125 query jobs) | 1.6 GB | 436 MB |
| of which the 103 test queries | 1.3 GB | 331 MB |
| `make forecast` | 42 MB | under 4 MB |
| `make backtest` | 31 MB | under 1 MB |

Almost all of the bill is BigQuery's 10 MB minimum per table per query, not data. The free 1 TiB a month covers about 680 full builds. The partitioning measurements are in [cost-and-governance.md](cost-and-governance.md#partitioning-and-clustering). The surprise there was that clustering saves nothing at this size.

## What this run did not cover

- **The service accounts.** I ran everything with my own user credentials. Terraform created both accounts and their grants, but I haven't run the pipeline as `globalmart-pipeline` or confirmed that `globalmart-dashboard` is refused on raw.
- **Source freshness.** `dbt source freshness` would fail by design: the generated data is static.
