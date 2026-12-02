# Architecture

```mermaid
flowchart LR
    subgraph sources["Sources"]
        orders_db["Orders DB"]
        crm["CRM"]
        inventory["Inventory system"]
        clickstream["Website clickstream"]
    end

    subgraph ingestion["Ingestion"]
        generator["generate.py<br/>synthetic extracts"]
        loader["load_raw.py<br/>BigQuery load jobs"]
    end

    subgraph bigquery["BigQuery"]
        raw["raw<br/>extracts as STRING"]
        seeds["seeds<br/>FX rates, countries"]
        staging["staging<br/>typed, deduplicated,<br/>PII hashed"]
        snapshots["snapshots<br/>customer SCD2"]
        intermediate["intermediate<br/>USD conversion,<br/>sessions"]
        marts["marts<br/>star schema"]
        ml["ml<br/>ARIMA_PLUS forecast"]
    end

    subgraph consumption["Consumption"]
        dashboard["Streamlit dashboard"]
        analyses["SQL analyses"]
        dbt_docs["dbt docs<br/>and lineage"]
    end

    subgraph governance["Governance"]
        terraform["Terraform<br/>datasets, accounts,<br/>IAM"]
        tests["dbt tests"]
        ci["GitHub Actions CI"]
        cost_caps["byte caps<br/>budget alert"]
    end

    orders_db --> generator
    crm --> generator
    inventory --> generator
    clickstream --> generator
    generator --> loader
    loader --> raw
    raw --> staging
    seeds --> staging
    staging --> snapshots
    staging --> intermediate
    snapshots --> marts
    intermediate --> marts
    marts --> ml
    marts --> dashboard
    ml --> dashboard
    marts --> analyses
    marts --> dbt_docs
    governance -.-> bigquery
```

The data flows left to right and every step after loading is SQL inside BigQuery. I went with ELT (load first, transform in the warehouse) for the reasons in [ADR 002](decisions/002-elt-instead-of-etl.md).

## Layers

**Sources and ingestion.** GlobalMart's four systems are simulated by `data_generator/generate.py`, which writes one file per source table: a CSV for each database extract and newline-delimited JSON for the clickstream, because that is what tracking pipelines usually emit. The generator is seeded, so the same commit always produces the same files. `load_raw.py` loads them with BigQuery load jobs, which are free, and replaces each raw table on every run. Its `--as-of` flag rebuilds what each source would have exported on a past date. I use that to replay history, which matters for the snapshot and the incremental model below.

**raw.** One table per source table, every column STRING, plus `_loaded_at`. Keeping raw untyped means a bad value in a source can never fail the load. The typing happens in staging, where `safe_cast` turns a bad value into a null and a test catches it. This is the only dataset with unmasked PII, so it's the one place access has to be tight.

**seeds.** Three small CSVs version-controlled with the code: monthly FX rates, the list of countries, and every spelling of each country seen in a source (US, USA, United States, "germany ", Deutschland...). Mapping spellings through a seed instead of a `case` statement means a new spelling is a one-line data change, and the `not_null` test on each staged country code tells me when one shows up.

**staging.** One view per raw table. This is where the cleaning happens: casting, trimming, deduplicating the double-loaded order rows and events with `qualify row_number()`, mapping countries to ISO codes, and hashing email and phone. Names and street addresses are dropped here because nothing downstream uses them. Staging is views, so it costs no storage and is always current with raw.

**snapshots.** `snap_customers` keeps SCD type 2 history of the CRM. It reads the staging view, not raw, so the history table only ever holds hashed PII. [ADR 004](decisions/004-scd2-for-customers.md) covers why and what it costs.

**intermediate.** Logic shared by more than one mart: order lines joined to their order and converted to USD, web events assigned to sessions (30-minute inactivity rule), and daily units sold per product.

**marts.** The star schema the business uses: three facts and four dimensions, documented in [data-model.md](data-model.md). Facts are partitioned by month and clustered on the columns reports filter by. `fct_sales` is incremental.

**ml.** BigQuery ML trains an ARIMA_PLUS model per product category on monthly units and writes a 3-month forecast table. It lives outside dbt (`ml/forecast_demand.sql`) because `CREATE MODEL` is not something dbt materializes natively, and a plain SQL script is easier to read than a custom materialization.

**Consumption.** A Streamlit dashboard reads only marts and ml. The `dbt/analyses` folder has one query per business question. `make docs` serves dbt's documentation site with the lineage graph and every model and column description.

**Governance** runs across all of it: Terraform owns the datasets and IAM, about 100 dbt tests run on every build, CI lints and parses everything on each push, and cost caps sit on every query path. Details in [cost-and-governance.md](cost-and-governance.md).

## Run order

```
make setup generate infra   # once
make history                # replay quarterly CRM exports into the snapshot
make load build             # full load, then dbt seed + snapshot + run + test
make forecast dashboard
```

`make history` exists because a dbt snapshot only sees the source at the moment it runs. Without the replay, a fresh project would have one version per customer and SCD2 would have nothing to show.

To watch the incremental model work on a fresh project: `make load AS_OF=2026-09-30 build`, then `make load build`. The second build merges about 14k changed order lines instead of rebuilding all 88,740. On BigQuery the result matched a full rebuild row for row ([findings](findings.md#the-incremental-merge)), and `assert_fct_sales_reconciles_to_order_lines` checks line count and totals after every build.

## Free tier, not sandbox

The brief asked for this to run in the BigQuery free tier or sandbox. It runs in the free tier: a project with billing enabled, where this volume stays inside the free 1 TiB of queries and 10 GiB of storage per month. It does not run in the sandbox (no billing account), for two reasons I found while designing it. The sandbox doesn't allow DML, and both the incremental `merge` and `dbt snapshot` are DML. It also expires partitions after 60 days, which would delete most of two years of partitioned history the moment it loads. The budget alert in Terraform is there so a billing-enabled project still can't surprise anyone.

## Repo layout

It follows the layout in the brief with a few additions:

- `data/` is gitignored generator output. Generated data doesn't belong in git when one command recreates it.
- `data_generator/check_output.py` asserts that every planned data problem actually appears in the output. CI runs it, so a generator change can't quietly remove the mess the dbt models are supposed to clean.
- `ml/run_sql.py` runs a SQL file as one BigQuery script with the same byte cap as dbt. `ml/backtest_demand.sql` checks the forecast against a baseline.
- `dbt/analyses/` holds the business-question queries. Inside the dbt project they can use `ref()` and show up in lineage.
- `dbt/tests/generic/` holds two small generic tests I wrote instead of adding the dbt_utils package.
- `.sqlfluff` sits at the repo root so the same lint config covers `dbt/` and `ml/`.
