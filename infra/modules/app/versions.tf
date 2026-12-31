terraform {
  required_version = ">= 1.11"

  required_providers {
    # the beta provider under the usual name: it has everything the ordinary one has, and Firebase
    google = {
      source                = "hashicorp/google-beta"
      version               = "~> 8.0"
      configuration_aliases = [google.setup]
    }
    time = {
      source  = "hashicorp/time"
      version = "~> 0.13"
    }
  }
}
