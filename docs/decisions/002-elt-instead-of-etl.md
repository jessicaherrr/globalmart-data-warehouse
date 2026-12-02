# 002: ELT instead of ETL

**Status:** accepted

## Context

Data from four systems has to be cleaned before anyone can report on it: country codes differ, there are four currencies, orders are loaded twice, statuses change after the fact, and CRM emails are broken. That cleaning can happen before loading (ETL, in Python or a tool like Dataflow) or after loading, as SQL in the warehouse (ELT).

## Decision

ELT. The loader does no cleaning at all: it loads every source column as STRING into the `raw` dataset. All cleaning and modelling happens in dbt.

- **Raw is a replayable record.** Because raw holds what the source sent, any model can be rebuilt from it after a bug fix. The SCD2 replay and the incremental test in this project both depend on that.
- **One language, tested.** Every transformation is SQL in version control with tests next to it, and `dbt docs` shows how each column was derived. ETL code in Python tends to end up as logic nobody can see from the warehouse side.
- **The warehouse does the heavy work.** BigQuery scales the compute and the loader stays trivial. A load job is free, while a transformation cluster is something to run and pay for.
- **Untyped raw can't fail on bad data.** A value like `"12,5"` in a numeric column becomes null in staging (`safe_cast`) and fails a test. In ETL, a load that rejects the whole file is the usual result.

## Consequences

- **PII lands in the warehouse unmasked.** That is the main cost of ELT. Raw emails and phone numbers sit in `globalmart_raw` until staging hashes them. I handle this with access control: only the pipeline service account can read raw, and the dashboard account can't. In production I'd add policy tags on those columns (see [cost-and-governance.md](../cost-and-governance.md)). If regulation required that PII never land unmasked, hashing would have to move into the loader, and that one step would become ETL.
- Raw storage is duplicated by staging and marts. At this size that's a few tens of MB. Staging is views, so it isn't stored twice.
- Analysts have to know not to query raw. Separate datasets and IAM make that the default rather than a convention.

## Alternatives considered

**Dataflow or Spark for transformations.** Justified for streaming or for transformations SQL can't express. Neither applies here, and they bring a cluster or job runtime to operate.

**Typed raw tables (schema-on-load).** Cleaner raw tables, but the first malformed value in a source would fail the load and block every downstream table. I'd rather have a test failure on one column than a missing day of data.
