locals {
  # One dataset per layer, so access can be granted per layer instead of per table.
  datasets = {
    raw = {
      description  = "Source extracts loaded as-is by data_generator/load_raw.py. Contains unmasked PII."
      contains_pii = true
    }
    seeds = {
      description  = "Reference data from dbt seeds: currency rates and country code mappings."
      contains_pii = false
    }
    staging = {
      description  = "dbt staging views: renamed, typed, deduplicated. Email and phone are hashed here."
      contains_pii = false
    }
    intermediate = {
      description  = "dbt intermediate views: joins and business logic shared by several marts."
      contains_pii = false
    }
    snapshots = {
      description  = "dbt snapshot of CRM customers (SCD2 history). Only hashed PII."
      contains_pii = false
    }
    marts = {
      description  = "Star schema for reporting: facts and dimensions. What the dashboard reads."
      contains_pii = false
    }
    ml = {
      description  = "BigQuery ML models and forecast output tables."
      contains_pii = false
    }
  }
}

resource "google_project_service" "bigquery" {
  service            = "bigquery.googleapis.com"
  disable_on_destroy = false
}

resource "google_project_service" "iam" {
  service            = "iam.googleapis.com"
  disable_on_destroy = false
}

resource "google_bigquery_dataset" "layer" {
  for_each = local.datasets

  dataset_id                 = "${var.dataset_prefix}_${each.key}"
  description                = each.value.description
  location                   = var.location
  delete_contents_on_destroy = var.allow_destroy_with_data

  labels = {
    layer        = each.key
    contains_pii = tostring(each.value.contains_pii)
    managed_by   = "terraform"
  }

  depends_on = [google_project_service.bigquery]
}
