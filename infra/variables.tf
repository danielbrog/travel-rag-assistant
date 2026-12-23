# No defaults: the real values live in the git-ignored terraform.tfvars
# (see terraform.tfvars.example).

variable "aws_region" {
  description = "AWS region for the app. Must be the Neon database's region."
  type        = string
}

variable "budget_alert_email" {
  description = "Email address that receives the budget alerts."
  type        = string
  sensitive   = true # hidden in plan output, so the output can be shared

  validation {
    condition     = can(regex("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", var.budget_alert_email))
    error_message = "budget_alert_email must be an email address."
  }
}

variable "site_domain" {
  description = "The address the site is served at, for example travel.example.com."
  type        = string

  validation {
    # CloudFront only accepts lowercase alternate domain names.
    condition     = can(regex("^[a-z0-9-]+(\\.[a-z0-9-]+)+$", var.site_domain))
    error_message = "site_domain must be a lowercase domain name like travel.example.com."
  }
}

# The backend Lambda (lambda.tf). The four Anthropic ids are Claude console identifiers, not
# secrets, but personal: kept out of git and plan output. All are required, so a missing one
# fails at plan instead of as a 503 later.

variable "backend_image_tag" {
  description = "The image the Lambda starts with: a tag scripts/deploy_backend.py printed. Used only when the function is created; the script deploys code after that."
  type        = string

  validation {
    condition     = can(regex("^[0-9a-f]{12}$", var.backend_image_tag))
    error_message = "backend_image_tag must be 12 lowercase hex characters, as the script prints it."
  }
}

variable "access_code" {
  description = "The access code visitors type (ADR 0015). Published in the README; a bot deterrent, not a secret."
  type        = string
  sensitive   = true

  validation {
    # The startswith check catches the example file's [access-code] placeholder.
    condition     = can(regex("^[!-~]+$", var.access_code)) && !startswith(var.access_code, "[")
    error_message = "access_code must be printable ASCII with no spaces, and not the [placeholder]."
  }
}

variable "anthropic_federation_rule_id" {
  description = "The Claude console federation rule the Lambda's role signs in through (fdrl_...)."
  type        = string
  sensitive   = true

  validation {
    condition     = can(regex("^fdrl_[A-Za-z0-9]+$", var.anthropic_federation_rule_id))
    error_message = "anthropic_federation_rule_id must look like fdrl_..."
  }
}

variable "anthropic_organization_id" {
  description = "The Anthropic organization's id (a UUID)."
  type        = string
  sensitive   = true

  validation {
    condition     = can(regex("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", var.anthropic_organization_id))
    error_message = "anthropic_organization_id must be a lowercase UUID."
  }
}

variable "anthropic_service_account_id" {
  description = "The Claude service account the rule maps to (svac_...)."
  type        = string
  sensitive   = true

  validation {
    condition     = can(regex("^svac_[A-Za-z0-9]+$", var.anthropic_service_account_id))
    error_message = "anthropic_service_account_id must look like svac_..."
  }
}

variable "anthropic_workspace_id" {
  description = "The dedicated Claude workspace with the $5 monthly spend limit (wrkspc_...)."
  type        = string
  sensitive   = true

  validation {
    condition     = can(regex("^wrkspc_[A-Za-z0-9]+$", var.anthropic_workspace_id))
    error_message = "anthropic_workspace_id must look like wrkspc_..."
  }
}

# Optional: left unset, the key is left out of the Lambda's environment and the app's default
# applies (an empty value would break the app). try() keeps a null from erroring in the check.

variable "daily_question_cap" {
  description = "Questions a day for everyone combined (default 200, ADR 0015)."
  type        = number
  default     = null

  validation {
    condition     = var.daily_question_cap == null || try(var.daily_question_cap >= 0 && floor(var.daily_question_cap) == var.daily_question_cap, false)
    error_message = "daily_question_cap must be a whole number, 0 or more."
  }
}

variable "answer_model" {
  description = "The Claude model that answers (default: the app's, Claude Haiku)."
  type        = string
  default     = null

  validation {
    condition     = var.answer_model == null || try(trimspace(var.answer_model) != "", false)
    error_message = "answer_model must not be blank: leave it unset for the default."
  }
}

variable "keep_warm_enabled" {
  description = "Run the keep-warm ping every 5 minutes (keep_warm.tf). false pauses it with one apply."
  type        = bool
  default     = true
  nullable    = false
}
