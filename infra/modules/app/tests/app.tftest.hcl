# Plans each environment with a stand-in for Google Cloud, so nothing is created and no login is needed.
# Run from infra/modules/app: terraform init -backend=false, then terraform test

mock_provider "google" {}
mock_provider "google" {
  alias = "setup"
}
mock_provider "time" {}

variables {
  billing_account = "012345-6789AB-CDEF01"
}

run "dev" {
  command = plan
  variables {
    environment = "dev"
  }

  assert {
    condition     = google_project.app.project_id == "band-pdf-manager-dev"
    error_message = "dev must have its own project"
  }
  assert {
    condition     = google_firebase_hosting_site.app.site_id == google_project.app.project_id
    error_message = "the site must have the project's name"
  }
  assert {
    condition     = google_iam_workload_identity_pool_provider.github.attribute_condition == "assertion.repository == 'angrygorrilla/Band_PDF_Manager' && assertion.ref == 'refs/heads/dev'"
    error_message = "only this repository's dev branch may deploy dev"
  }
}

run "test" {
  command = plan
  variables {
    environment = "test"
  }

  assert {
    condition     = google_project.app.project_id == "band-pdf-manager-test"
    error_message = "test must have its own project"
  }
  assert {
    condition     = endswith(google_iam_workload_identity_pool_provider.github.attribute_condition, "assertion.ref == 'refs/heads/test'")
    error_message = "only the test branch may deploy test"
  }
  assert {
    condition     = google_storage_bucket.jobs.name == "band-pdf-manager-test-jobs" && google_storage_bucket.jobs.public_access_prevention == "enforced"
    error_message = "the bucket must be test's own, and private"
  }
  assert {
    condition     = toset(keys(google_firestore_index.app)) == toset(["jobs-auth0_sub-created_at", "jobs-status-updated_at"])
    error_message = "every index in firestore.indexes.json must be there"
  }
  assert {
    condition     = alltrue([for site in google_apikeys_key.picker.restrictions[0].browser_key_restrictions[0].allowed_referrers : startswith(site, "https://")])
    error_message = "the picker key must work only from our sites"
  }
}

run "live_is_refused" {
  command = plan
  variables {
    environment = "live"
  }
  expect_failures = [var.environment]
}
