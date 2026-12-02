"""Run a .sql file against BigQuery as one multi-statement script and print the last result.

Used for the BigQuery ML steps, which live outside dbt because CREATE MODEL isn't a table or
view dbt can manage. Dataset names in the SQL are unqualified by project, so they resolve
against GCP_PROJECT_ID from .env.

    python ml/run_sql.py ml/forecast_demand.sql
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from dotenv import load_dotenv
from google.cloud import bigquery

# Same cap as the dbt profile: any statement that would scan more than 1 GB fails instead.
MAXIMUM_BYTES_BILLED = 1_000_000_000


def run_script(client: bigquery.Client, sql: str) -> bigquery.QueryJob:
    job_config = bigquery.QueryJobConfig(maximum_bytes_billed=MAXIMUM_BYTES_BILLED)
    job = client.query(sql, job_config=job_config)
    job.result()
    return job


def print_rows(rows: bigquery.table.RowIterator) -> None:
    rows = list(rows)
    if not rows:
        return
    columns = list(rows[0].keys())
    widths = [max(len(c), *(len(str(r[c])) for r in rows)) for c in columns]
    print("  ".join(c.ljust(w) for c, w in zip(columns, widths)))
    for row in rows:
        print("  ".join(str(row[c]).ljust(w) for c, w in zip(columns, widths)))


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a SQL script in BigQuery.")
    parser.add_argument("sql_file", type=Path)
    args = parser.parse_args()
    load_dotenv()

    client = bigquery.Client(project=os.environ["GCP_PROJECT_ID"], location=os.getenv("BQ_LOCATION", "US"))
    job = run_script(client, args.sql_file.read_text())
    # For a script, result() returns the rows of the last statement.
    print_rows(job.result())
    billed_mb = (job.total_bytes_billed or 0) / 1e6
    print(f"\n{args.sql_file}: done, {billed_mb:,.0f} MB billed across all statements")


if __name__ == "__main__":
    main()
