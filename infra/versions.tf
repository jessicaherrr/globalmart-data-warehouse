terraform {
  required_version = ">= 1.6"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 8.0"
    }
  }

  # State stays local because I'm the only one applying this. With a team I would move it to a
  # GCS backend with object versioning so two people can't apply over each other.
}

provider "google" {
  project = var.project_id
  region  = var.location
}
