output "github_variables" {
  description = "Repository variables to add on GitHub, with the OAuth client's ID. None is secret"
  value = {
    "${upper(var.environment)}_FIREBASE_API_KEY"           = data.google_firebase_web_app_config.app.api_key
    "${upper(var.environment)}_WORKLOAD_IDENTITY_PROVIDER" = google_iam_workload_identity_pool_provider.github.name
  }
}

output "pages" {
  description = "Where the steps done by hand are, and the site"
  value = {
    google_login = "https://console.firebase.google.com/project/${local.environment.project}/authentication/providers"
    oauth_client = "https://console.cloud.google.com/auth/clients?project=${local.environment.project}"
    site         = local.sites[0]
  }
}
