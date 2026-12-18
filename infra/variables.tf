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
