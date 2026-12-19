terraform {
  required_version = ">= 1.6"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
  }
}

variable "project" { type = string }
variable "region" {
  type    = string
  default = "asia-south1"
}
variable "image" { type = string }
variable "sql_connection" { type = string }
variable "database_secret" { type = string }
variable "signing_secret" { type = string }
variable "groq_secret" { type = string }

provider "google" {
  project = var.project
  region  = var.region
}

resource "google_service_account" "runtime" {
  account_id   = "atlas-run"
  display_name = "Atlas runtime"
}

resource "google_storage_bucket" "documents" {
  name                        = "${var.project}-atlas-docs"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false
}

locals {
  secrets = {
    DATABASE_URL = var.database_secret
    SECRET       = var.signing_secret
    GROQ_API_KEY = var.groq_secret
  }
  member = "serviceAccount:${google_service_account.runtime.email}"
}

resource "google_storage_bucket_iam_member" "storage" {
  bucket = google_storage_bucket.documents.name
  role   = "roles/storage.objectUser"
  member = local.member
}

resource "google_secret_manager_secret_iam_member" "secret" {
  for_each  = local.secrets
  secret_id = each.value
  role      = "roles/secretmanager.secretAccessor"
  member    = local.member
}

resource "google_project_iam_member" "sql" {
  project = var.project
  role    = "roles/cloudsql.client"
  member  = local.member
}

resource "google_cloud_run_v2_service" "atlas" {
  name       = "atlas"
  location   = var.region
  depends_on = [google_project_iam_member.sql, google_storage_bucket_iam_member.storage, google_secret_manager_secret_iam_member.secret]
  template {
    service_account                  = google_service_account.runtime.email
    max_instance_request_concurrency = 8
    scaling {
      min_instance_count = 1
      max_instance_count = 2
    }
    volumes {
      name = "cloudsql"
      cloud_sql_instance { instances = [var.sql_connection] }
    }
    containers {
      image = var.image
      resources {
        limits   = { cpu = "2", memory = "4Gi" }
        cpu_idle = false
      }
      ports { container_port = 8080 }
      volume_mounts {
        name       = "cloudsql"
        mount_path = "/cloudsql"
      }
      dynamic "env" {
        for_each = { PRODUCTION = "true", MODELS = "true", BUCKET = google_storage_bucket.documents.name, HF_HUB_DISABLE_XET = "1" }
        content {
          name  = env.key
          value = env.value
        }
      }
      dynamic "env" {
        for_each = local.secrets
        content {
          name = env.key
          value_source {
            secret_key_ref {
              secret  = env.value
              version = "latest"
            }
          }
        }
      }
    }
  }
}

output "service_url" { value = google_cloud_run_v2_service.atlas.uri }
