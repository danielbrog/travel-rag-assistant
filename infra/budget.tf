# The $5 monthly AWS cost alert (ADR 0008). It sees only this account's AWS costs: Claude is
# billed by Anthropic (capped by the console spending limit) and Neon by Neon.
resource "aws_budgets_budget" "monthly" {
  name         = "travel-guide-monthly"
  budget_type  = "COST"
  time_unit    = "MONTHLY"
  limit_amount = "5"
  limit_unit   = "USD"

  # Track gross spend: credits or refunds could otherwise hold the net cost at $0 and keep the
  # alert silent while real usage grows.
  cost_types {
    include_credit = false
    include_refund = false
  }

  # Email when actual spend passes $5.
  notification {
    notification_type          = "ACTUAL"
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    subscriber_email_addresses = [var.budget_alert_email]
  }

  # Email earlier, when AWS forecasts the month will pass $5 (needs ~5 weeks of history).
  notification {
    notification_type          = "FORECASTED"
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    subscriber_email_addresses = [var.budget_alert_email]
  }
}
