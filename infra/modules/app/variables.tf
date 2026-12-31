variable "environment" {
  description = "Which environment of deploy/settings.json to build"
  type        = string

  validation {
    condition = contains([
      for name, e in jsondecode(file("${path.module}/../../../deploy/settings.json")).environments : name if e.terraform
    ], var.environment)
    error_message = "This environment is not in deploy/settings.json, or is not managed by Terraform (the live one is not)."
  }
}

variable "billing_account" {
  description = "The billing account the project uses, like 012345-6789AB-CDEF01"
  type        = string

  validation {
    condition     = can(regex("^[0-9A-F]{6}-[0-9A-F]{6}-[0-9A-F]{6}$", var.billing_account))
    error_message = "A billing account ID looks like 012345-6789AB-CDEF01. `gcloud billing accounts list` shows yours."
  }
}

variable "monthly_budget" {
  description = "Google emails the billing account's admins at half of this and at all of it, in the account's own currency. It does not stop anything"
  type        = number
  default     = 5
}
