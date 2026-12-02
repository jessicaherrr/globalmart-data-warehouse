# 001: BigQuery over Snowflake

**Status:** accepted

## Context

GlobalMart needs one warehouse for four sources, with reporting that runs in bursts (month-end, Monday mornings) and near-zero load in between. Leadership also wants forecasting. Nobody on the team is a DBA, and the data is small today (tens of MB) but growing about 3% a month.

Snowflake and BigQuery were the two serious options. Both separate storage from compute, both work with dbt, and both would handle this volume easily, so the decision comes down to how each charges for compute and what each adds on top.

## Decision

BigQuery, on on-demand pricing.

- **No compute to size or leave running.** BigQuery on-demand bills per byte scanned, with the first 1 TiB a month free. Snowflake bills per second that a virtual warehouse runs, with a 60-second minimum each time it resumes. For bursty, mostly idle reporting, paying per query fits better than paying for uptime, and there is no warehouse size to choose.
- **Forecasting in SQL.** BigQuery ML trains ARIMA_PLUS models with `CREATE MODEL` on data that's already there. The forecast in this project is about 70 lines of SQL including comments, with no separate ML platform or data export.
- **Free tier for development.** The whole project, including two years of history, runs inside the free tier.

## Consequences

- On-demand pricing makes a careless query expensive, since cost scales with bytes scanned rather than time. I put three guards in place: `maximum_bytes_billed` (1 GB) on every query path, partitioning and clustering on the facts, and a budget alert in Terraform.
- The BigQuery **sandbox** (no billing account) can't run this project: it blocks DML, which `merge` and `dbt snapshot` need, and expires partitions after 60 days. A billing account is required even though the bill stays at $0.
- Some features differ. Snowflake's zero-copy clone of a whole database makes throwaway dev environments cheap; in BigQuery I'd clone table by table. BigQuery's time travel is capped at 7 days, where Snowflake's can be longer on higher editions.

## Alternatives considered

**Snowflake.** A better fit if GlobalMart were multi-cloud or already on AWS, or needed cross-account data sharing. Credit-based pricing is easier to predict for steady workloads. I'd revisit if usage became constant enough that a reserved, always-on warehouse cost less than per-byte billing. The BigQuery equivalent of that move is slot reservations (editions), which doesn't require changing warehouse.

**Postgres replica for analytics.** Cheapest to start, but the brief says the operational databases are already struggling, and a row store doesn't scan wide history efficiently. This would postpone the problem, not fix it.
