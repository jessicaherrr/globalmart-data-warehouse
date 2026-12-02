# 003: Star schema for the marts

**Status:** accepted

## Context

The questions leadership asks slice the same few measures (revenue, units, sessions, stock) by the same few attributes (country, category, date, customer). They also want to compare across processes, for example revenue next to web conversion for the same country and month. The marts layer had to make that easy without every analyst re-joining staging tables.

## Decision

A Kimball-style star schema: three facts at their natural grain (`fct_sales` per order line, `fct_inventory_daily` per product-day, `fct_web_sessions` per session) and four shared dimensions (`dim_date`, `dim_geography`, `dim_product`, `dim_customer`).

- **Shared dimensions make cross-process questions straightforward.** Sales and sessions both carry `country_code` from the same `dim_geography`, so "revenue vs. conversion by country" lines up by construction. That only works because every source's country spelling is mapped to one ISO code in staging.
- **Each fact keeps its grain.** Mixing order lines, daily stock and sessions in one table would need either aggregation (losing detail) or repetition (double counting).
- **It's the model most analysts and BI tools already expect**, so the marts need less explanation.

## Consequences

- Queries need joins. BigQuery handles star joins on small dimensions well, and the dimensions here are tiny (7 to ~11k rows).
- Where a join would block clustering, I denormalize: `product_category` is copied into `fct_sales` and `fct_inventory_daily` so those tables can be clustered on it. That's a deliberate hybrid. It works because category changes rarely, and when it does, the next full refresh picks it up.
- Three facts mean three tables to keep consistent. The `assert_no_orphan_facts` test checks every foreign key in every fact against its dimension in one query.

## Alternatives considered

**One big table (OBT).** One wide, pre-joined table per dashboard is the fastest to query and popular on BigQuery. I'd add one later if a dashboard needed it, built *from* the star, not instead of it. As the base layer, an OBT copies dimension attributes onto every row, so a change means rewriting the whole table, and each new question tends to need its own table.

**Data Vault.** Its strength is integrating many sources that change often, with full auditability. For four sources and one engineer, hubs, links and satellites would triple the number of models without answering any business question sooner.
