output "dataset_ids" {
  description = "Dataset per layer."
  value       = { for layer, ds in google_bigquery_dataset.layer : layer => ds.dataset_id }
}

output "pipeline_service_account" {
  value = google_service_account.pipeline.email
}

output "dashboard_service_account" {
  value = google_service_account.dashboard.email
}
