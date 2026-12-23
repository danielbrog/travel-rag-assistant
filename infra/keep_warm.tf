# The keep-warm ping (docs/deployment.md section 13, ADR 0005): every 5 minutes EventBridge
# Scheduler invokes the backend Lambda directly with {"source":"keep-warm"}. That isn't an HTTP
# event, so the Lambda Web Adapter passes it to AWS_LWA_PASS_THROUGH_PATH (/api/warm, set in the
# Dockerfile), which loads the model and embeds one text: one copy stays ready between visitors.
# It never calls Neon or Claude. keep_warm_enabled = false pauses the schedule; nothing is
# destroyed.

# Its own group: a schedule can't carry tags but a group can (default_tags), and the role's
# trust below is pinned to it.
resource "aws_scheduler_schedule_group" "keep_warm" {
  name = "travel-guide"
}

# The identity Scheduler uses to invoke the function. The two conditions stop another account,
# or another schedule group, from using it (AWS's confused deputy guidance pins SourceArn to the
# group, not to one schedule).
resource "aws_iam_role" "keep_warm" {
  name = "travel-guide-keep-warm"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "scheduler.amazonaws.com" }
      Action    = "sts:AssumeRole"
      Condition = {
        StringEquals = {
          "aws:SourceAccount" = local.account_id
          "aws:SourceArn"     = aws_scheduler_schedule_group.keep_warm.arn
        }
      }
    }]
  })
}

# Invoke this one function, unqualified (the target is the unqualified ARN), and nothing else.
resource "aws_iam_role_policy" "keep_warm" {
  name = "travel-guide-keep-warm"
  role = aws_iam_role.keep_warm.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid      = "InvokeTheBackend"
      Effect   = "Allow"
      Action   = "lambda:InvokeFunction"
      Resource = local.backend_function_arn
    }]
  })
}

# Scheduler invokes asynchronously, and by default Lambda retries a failed async event twice
# and keeps it up to 6 hours. A lost ping is replaced by the next one, so no retries and a
# 60 s limit (the minimum). Synchronous callers (API Gateway, aws lambda invoke) are unaffected.
resource "aws_lambda_function_event_invoke_config" "backend" {
  function_name                = aws_lambda_function.backend.function_name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 60
}

resource "aws_scheduler_schedule" "keep_warm" {
  name                = "travel-guide-keep-warm"
  group_name          = aws_scheduler_schedule_group.keep_warm.name
  schedule_expression = "rate(5 minutes)"
  state               = var.keep_warm_enabled ? "ENABLED" : "DISABLED"

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn = local.backend_function_arn
    # sensitive(): the role ARN holds the account id.
    role_arn = sensitive(aws_iam_role.keep_warm.arn)
    input    = jsonencode({ source = "keep-warm" })

    # Set both: the provider's defaults are 185 retries over 24 hours.
    retry_policy {
      maximum_retry_attempts       = 0
      maximum_event_age_in_seconds = 60
    }
  }

  # No ping before its permission and the no-retry settings exist.
  depends_on = [
    aws_iam_role_policy.keep_warm,
    aws_lambda_function_event_invoke_config.backend,
  ]
}
