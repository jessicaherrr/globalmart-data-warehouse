"""Load the generator output into the raw BigQuery dataset.

Each run replaces the raw tables (WRITE_TRUNCATE). Every source column is loaded as STRING so a
bad value in a source system can never fail the load; typing happens in dbt staging, where
safe_cast plus tests make bad values visible instead of fatal. Load jobs are free in BigQuery,
so reloading everything costs nothing at this size.

--as-of YYYY-MM-DD loads only what the source systems had produced by the end of that day.
That makes it possible to replay history: load an older cut, run dbt, then load everything and
watch the incremental model pick up late orders and status changes. For the CRM it rebuilds the
export that day would have produced (latest version of each customer), which is how the
customer snapshot gets real SCD2 history.

Usage:
    python data_generator/load_raw.py                         # everything
    python data_generator/load_raw.py --as-of 2026-09-30      # a past cut
    python data_generator/load_raw.py --tables crm__customers --as-of 2025-05-31
    python data_generator/load_raw.py --dry-run               # row counts only, no BigQuery
"""

from __future__ import annotations

import argparse
import io
import json
import os
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv


@dataclass(frozen=True)
class RawTable:
    name: str
    file: str
    as_of_column: str  # rows whose value (first 10 chars, a date) is after --as-of are left out


RAW_TABLES = [
    RawTable("orders_db__orders", "orders_db__orders.csv", "_extracted_at"),
    RawTable("orders_db__order_items", "orders_db__order_items.csv", "_extracted_at"),
    RawTable("crm__customers", "crm__customers_history.csv", "updated_at"),
    RawTable("inventory__products", "inventory__products.csv", "launched_on"),
    RawTable("inventory__stock_levels", "inventory__stock_levels.csv", "snapshot_date"),
    RawTable("web__events", "web__events.jsonl", "event_ts"),
]


def read_csv_table(path: Path, table: RawTable, as_of: str | None) -> pd.DataFrame:
    df = pd.read_csv(path, dtype=str, keep_default_na=False, na_values=[""])
    if as_of:
        df = df[df[table.as_of_column].str[:10] <= as_of]
    if table.name == "crm__customers":
        # The CRM only exports current state: keep the latest version of each customer.
        df = df.sort_values("updated_at", kind="stable").drop_duplicates("customer_id", keep="last")
    return df.reset_index(drop=True)


def read_events(path: Path, as_of: str | None) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        events = [json.loads(line) for line in f]
    if as_of:
        events = [e for e in events if e["event_ts"][:10] <= as_of]
    return events


def load_dataframe(client, table_id: str, df: pd.DataFrame, loaded_at: datetime) -> None:
    from google.cloud import bigquery

    df = df.assign(_loaded_at=loaded_at)
    schema = [bigquery.SchemaField(col, "STRING") for col in df.columns if col != "_loaded_at"]
    schema.append(bigquery.SchemaField("_loaded_at", "TIMESTAMP"))
    job_config = bigquery.LoadJobConfig(schema=schema, write_disposition="WRITE_TRUNCATE")
    client.load_table_from_dataframe(df, table_id, job_config=job_config).result()


def load_events(client, table_id: str, events: list[dict], loaded_at: datetime) -> None:
    """Load clickstream as newline-delimited JSON so the nested `context` object stays a RECORD.

    The schema is explicit and unknown fields are rejected, so if the tracking team adds a field
    the load fails and someone notices, instead of the field being dropped silently.
    """
    from google.cloud import bigquery

    stamp = loaded_at.strftime("%Y-%m-%d %H:%M:%S.%f")
    body = "".join(json.dumps({**e, "_loaded_at": stamp}, ensure_ascii=False) + "\n" for e in events)

    def string(name: str) -> bigquery.SchemaField:
        return bigquery.SchemaField(name, "STRING")

    schema = [
        string("event_id"), string("anonymous_id"), string("customer_id"), string("event_type"),
        string("event_ts"), string("page_url"), string("product_sku"), string("order_id"),
        bigquery.SchemaField("context", "RECORD", fields=[string("device_type"), string("geo_country")]),
        bigquery.SchemaField("_loaded_at", "TIMESTAMP"),
    ]
    job_config = bigquery.LoadJobConfig(
        schema=schema,
        source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
        write_disposition="WRITE_TRUNCATE",
    )
    file = io.BytesIO(body.encode("utf-8"))
    client.load_table_from_file(file, table_id, job_config=job_config).result()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Load generated extracts into the raw dataset.")
    parser.add_argument("--data-dir", type=Path, default=Path("data/raw"))
    parser.add_argument("--as-of", type=lambda s: date.fromisoformat(s).isoformat(), default=None)
    parser.add_argument("--tables", nargs="+", choices=[t.name for t in RAW_TABLES], default=None)
    parser.add_argument("--dry-run", action="store_true", help="print row counts without connecting")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    load_dotenv()
    tables = [t for t in RAW_TABLES if args.tables is None or t.name in args.tables]
    loaded_at = datetime.now(timezone.utc)

    client = None
    if not args.dry_run:
        from google.cloud import bigquery

        client = bigquery.Client(project=os.environ["GCP_PROJECT_ID"], location=os.getenv("BQ_LOCATION", "US"))
    dataset = os.getenv("BQ_RAW_DATASET", "globalmart_raw")

    print(f"loading {'everything' if args.as_of is None else 'data up to ' + args.as_of} into {dataset}")
    for table in tables:
        path = args.data_dir / table.file
        table_id = f"{client.project}.{dataset}.{table.name}" if client else f"{dataset}.{table.name}"
        if table.file.endswith(".jsonl"):
            rows = read_events(path, args.as_of)
            if client:
                load_events(client, table_id, rows, loaded_at)
        else:
            rows = read_csv_table(path, table, args.as_of)
            if client:
                load_dataframe(client, table_id, rows, loaded_at)
        print(f"  {table_id}: {len(rows):,} rows{' (dry run)' if args.dry_run else ''}")


if __name__ == "__main__":
    main()
