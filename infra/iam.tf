# Two identities with different blast radius:
#   pipeline  - runs the loader, dbt and the ML script. Writes every layer.
#   dashboard - runs Streamlit. Reads marts and ml only, so it can never see raw PII.
# Roles are granted on datasets, not the project, except jobUser which only exists at
# project level and lets the account run query jobs (it grants no data access by itself).

resource "google_service_account" "pipeline" {
  account_id   = "${var.dataset_prefix}-pipeline"
  display_name = "GlobalMart pipeline (loader, dbt, BigQuery ML)"
  depends_on   = [google_project_service.iam]
}

resource "google_service_account" "dashboard" {
  account_id   = "${var.dataset_prefix}-dashboard"
  display_name = "GlobalMart dashboard (read-only on marts)"
  depends_on   = [google_project_service.iam]
}

resource "google_project_iam_member" "job_user" {
  for_each = {
    pipeline  = google_service_account.pipeline.member
    dashboard = google_service_account.dashboard.member
  }

  project = var.project_id
  role    = "roles/bigquery.jobUser"
  member  = each.value
}

resource "google_bigquery_dataset_iam_member" "pipeline_editor" {
  for_each = google_bigquery_dataset.layer

  dataset_id = each.value.dataset_id
  role       = "roles/bigquery.dataEditor"
  member     = google_service_account.pipeline.member
}

resource "google_bigquery_dataset_iam_member" "dashboard_viewer" {
  for_each = toset(["marts", "ml"])

  dataset_id = google_bigquery_dataset.layer[each.key].dataset_id
  role       = "roles/bigquery.dataViewer"
  member     = google_service_account.dashboard.member
}
