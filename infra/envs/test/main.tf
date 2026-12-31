# The test environment: its own Google Cloud project, built by ../../modules/app
terraform {
  required_version = ">= 1.11"

  # what Terraform knows it has made. The bucket is in the live project; each environment has its own folder
  backend "gcs" {
    bucket = "band-pdf-manager-terraform"
    prefix = "test"
  }

  required_providers {
    google = {
      source  = "hashicorp/google-beta"
      version = "~> 8.0"
    }
    time = {
      source  = "hashicorp/time"
      version = "~> 0.13"
    }
  }
}

variable "billing_account" {
  description = "The billing account the project uses: `gcloud billing accounts list`"
  type        = string
}

locals {
  project = jsondecode(file("${path.module}/../../../deploy/settings.json")).environments["test"].project
}

# calls count towards the new project's own quotas
provider "google" {
  project               = local.project
  billing_project       = local.project
  user_project_override = true
}

# except before it exists, and while its APIs are being turned on
provider "google" {
  alias                 = "setup"
  user_project_override = false
}

module "app" {
  source          = "../../modules/app"
  environment     = "test"
  billing_account = var.billing_account

  providers = {
    google       = google
    google.setup = google.setup
  }
}

output "github_variables" {
  value = module.app.github_variables
}

output "pages" {
  value = module.app.pages
}
