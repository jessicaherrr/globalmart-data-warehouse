variable "project_id" {
  description = "GCP project that hosts the warehouse."
  type        = string
}

variable "location" {
  description = "BigQuery location for every dataset. Must match BQ_LOCATION in .env."
  type        = string
  default     = "US"
}

variable "dataset_prefix" {
  description = "Prefix for dataset names. dbt's profile uses the same value as its base dataset."
  type        = string
  default     = "globalmart"
}

variable "allow_destroy_with_data" {
  description = "Let `terraform destroy` drop datasets that still contain tables."
  type        = bool
  default     = false
}

variable "billing_account_id" {
  description = "Billing account for the budget alert (format XXXXXX-XXXXXX-XXXXXX). Leave empty to skip the budget."
  type        = string
  default     = ""
}

variable "monthly_budget_usd" {
  description = "Monthly budget that triggers email alerts at 50% and 100%."
  type        = number
  default     = 5
}
