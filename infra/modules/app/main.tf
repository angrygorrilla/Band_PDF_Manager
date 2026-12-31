# Everything one environment of Band PDF Manager needs in Google Cloud, in a project of its own.
#
# deploy/deploy.py then does each release: the API on Cloud Run, its settings, the cleanup schedule and the
# site. The names here must be the ones its Config uses; what both need to know is in deploy/settings.json.
# Some things are done by hand, and are never in Terraform's state: the secrets' values, Google login in
# Firebase and the OAuth client. "The dev and test sites" in README.md has the steps.

locals {
  settings    = jsondecode(file("${path.module}/../../../deploy/settings.json"))
  environment = local.settings.environments[var.environment]
  region      = local.settings.region
  sites       = [for domain in ["web.app", "firebaseapp.com"] : "https://${local.environment.project}.${domain}"]

  # using this instead of google_project.app.project_id makes a resource wait until the APIs are ready
  project = time_sleep.apis_ready.triggers.project
}

# ---- the project

resource "google_project" "app" {
  provider        = google.setup
  project_id      = local.environment.project
  name            = "Band PDF Manager ${var.environment}"
  billing_account = var.billing_account
  labels          = { firebase = "enabled" }
}

resource "google_project_service" "apis" {
  provider = google.setup
  for_each = toset(concat(local.settings.apis, [
    # what Terraform itself uses
    "billingbudgets.googleapis.com", "cloudbilling.googleapis.com", "cloudresourcemanager.googleapis.com",
    "firebase.googleapis.com", "iam.googleapis.com", "serviceusage.googleapis.com", "sts.googleapis.com",
  ]))

  project            = google_project.app.project_id
  service            = each.value
  disable_on_destroy = false
}

# an API can refuse calls for a little while after it is turned on
resource "time_sleep" "apis_ready" {
  create_duration = "90s"
  triggers        = { project = google_project.app.project_id }
  depends_on      = [google_project_service.apis]
}

resource "google_billing_budget" "monthly" {
  billing_account = var.billing_account
  display_name    = "Band PDF Manager ${var.environment}"

  budget_filter {
    projects = ["projects/${google_project.app.number}"]
  }
  amount {
    specified_amount {
      units = tostring(var.monthly_budget)
    }
  }
  threshold_rules {
    threshold_percent = 0.5
  }
  threshold_rules {
    threshold_percent = 1.0
  }
  depends_on = [time_sleep.apis_ready]
}

# ---- Firebase: the site and logging in

resource "google_firebase_project" "app" {
  project = local.project
}

# The order matters. The first site is the default one, and must have the project's name: the login's address
# and deploy.py both count on it. Turning on login (identitytoolkit) would create one by itself, perhaps under
# another name. https://firebase.google.com/docs/hosting/default-site
resource "google_firebase_hosting_site" "app" {
  project = google_firebase_project.app.project
  site_id = local.environment.project
}

resource "google_firebase_web_app" "app" {
  project      = google_firebase_project.app.project
  display_name = "Band PDF Manager ${var.environment}"
  depends_on   = [google_firebase_hosting_site.app]
}

data "google_firebase_web_app_config" "app" {
  project    = google_firebase_project.app.project
  web_app_id = google_firebase_web_app.app.app_id
}

resource "google_project_service" "login" {
  provider           = google.setup
  project            = google_project.app.project_id
  service            = "identitytoolkit.googleapis.com"
  disable_on_destroy = false
  depends_on         = [google_firebase_hosting_site.app]
}

# ---- who the parts of the app run as

resource "google_service_account" "api" {
  project      = local.project
  account_id   = "bpm-api"
  display_name = "Band PDF Manager API"
}

# Cloud Tasks and Cloud Scheduler sign their calls to the API as this one
resource "google_service_account" "tasks" {
  project      = local.project
  account_id   = "bpm-tasks"
  display_name = "Band PDF Manager tasks"
}

resource "google_project_iam_member" "api" {
  for_each = toset(local.settings.api_roles)
  project  = local.project
  role     = each.value
  member   = "serviceAccount:${google_service_account.api.email}"
}

# the API signs upload URLs as itself
resource "google_service_account_iam_member" "api_signs" {
  service_account_id = google_service_account.api.name
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = "serviceAccount:${google_service_account.api.email}"
}

# and creates tasks that carry the other account's token
resource "google_service_account_iam_member" "api_creates_tasks" {
  service_account_id = google_service_account.tasks.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.api.email}"
}

# ---- where data is kept

resource "google_firestore_database" "app" {
  project     = local.project
  name        = "(default)"
  location_id = local.region
  type        = "FIRESTORE_NATIVE"
}

resource "google_firestore_index" "app" {
  for_each = {
    for index in jsondecode(file("${path.module}/../../../firestore.indexes.json")).indexes :
    join("-", concat([index.collectionGroup], index.fields[*].fieldPath)) => index
  }

  project     = local.project
  database    = google_firestore_database.app.name
  collection  = each.value.collectionGroup
  query_scope = each.value.queryScope

  dynamic "fields" {
    for_each = each.value.fields
    content {
      field_path = fields.value.fieldPath
      order      = fields.value.order
    }
  }
}

# scores being worked on (work/), and saved Vision answers (vision/)
resource "google_storage_bucket" "jobs" {
  project                     = local.project
  name                        = "${local.environment.project}-jobs"
  location                    = local.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"

  lifecycle_rule {
    action {
      type = "Delete"
    }
    condition {
      age            = local.settings.work_files_days
      matches_prefix = ["work/"]
    }
  }
  # the browser uploads scores straight here
  cors {
    origin          = local.sites
    method          = ["PUT"]
    response_header = ["Content-Type"]
    max_age_seconds = 3600
  }
}

resource "google_storage_bucket_iam_member" "api" {
  bucket = google_storage_bucket.jobs.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.api.email}"
}

# Only the places for them: `deploy.py secrets` puts the values in, so they never reach Terraform's state
resource "google_secret_manager_secret" "app" {
  for_each  = toset(["bpm-google-client", "bpm-token-key"])
  project   = local.project
  secret_id = each.value

  replication {
    user_managed {
      replicas {
        location = local.region
      }
    }
  }
}

resource "google_secret_manager_secret_iam_member" "api" {
  for_each  = google_secret_manager_secret.app
  project   = local.project
  secret_id = each.value.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.api.email}"
}

# ---- running the app

resource "google_artifact_registry_repository" "images" {
  project                = local.project
  location               = local.region
  repository_id          = "bpm"
  format                 = "DOCKER"
  cleanup_policy_dry_run = false

  cleanup_policies {
    id     = "keep-newest-2"
    action = "KEEP"
    most_recent_versions {
      keep_count = 2
    }
  }
  cleanup_policies {
    id     = "delete-the-rest"
    action = "DELETE"
    condition {
      tag_state = "ANY"
    }
  }
}

resource "google_cloud_tasks_queue" "tasks" {
  project  = local.project
  location = local.region
  name     = "bpm-tasks"

  rate_limits {
    max_concurrent_dispatches = 2
  }
  retry_config {
    max_attempts = 2
  }
}

# The key for Google's file picker. Every visitor's browser gets it, so it is no secret: it works only from
# the site, and only for the picker (which Google shows in a frame from docs.google.com)
resource "google_apikeys_key" "picker" {
  project      = local.project
  name         = "bpm-picker"
  display_name = "Band PDF Manager file picker"

  restrictions {
    browser_key_restrictions {
      allowed_referrers = [for site in concat(local.sites, ["https://docs.google.com"]) : "${site}/*"]
    }
    api_targets {
      service = "picker.googleapis.com"
    }
  }
}

# ---- letting GitHub Actions deploy, without a stored key

resource "google_service_account" "deployer" {
  project      = local.project
  account_id   = "bpm-deployer"
  display_name = "Band PDF Manager deployer (GitHub Actions)"
}

resource "google_project_iam_member" "deployer" {
  for_each = toset(local.settings.deployer_roles)
  project  = local.project
  role     = each.value
  member   = "serviceAccount:${google_service_account.deployer.email}"
}

# the service runs as one of these, and the cleanup schedule signs as the other
resource "google_service_account_iam_member" "deployer_acts_as" {
  for_each = {
    api   = google_service_account.api.name
    tasks = google_service_account.tasks.name
  }
  service_account_id = each.value
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.deployer.email}"
}

resource "google_iam_workload_identity_pool" "github" {
  project                   = local.project
  workload_identity_pool_id = "github"
  display_name              = "GitHub Actions"
}

# only workflow runs on this repository's branch for this environment
resource "google_iam_workload_identity_pool_provider" "github" {
  project                            = local.project
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "github"
  attribute_mapping = {
    "google.subject"       = "assertion.sub"
    "attribute.repository" = "assertion.repository"
    "attribute.ref"        = "assertion.ref"
  }
  attribute_condition = join(" && ", [
    "assertion.repository == '${local.settings.repository}'",
    "assertion.ref == 'refs/heads/${local.environment.branch}'",
  ])
  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

resource "google_service_account_iam_member" "github_deploys" {
  service_account_id = google_service_account.deployer.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github.name}/attribute.repository/${local.settings.repository}"
}
