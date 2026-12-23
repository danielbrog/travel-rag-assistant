# The backend: FastAPI in a container image (built and pushed by scripts/deploy_backend.py), run
# by Lambda through the Lambda Web Adapter (docs/deployment.md section 10, ADR 0005). Terraform
# creates the function with var.backend_image_tag and then ignores the image: the script points
# the function at each new image, so a code deploy needs no apply.

data "aws_partition" "current" {}

locals {
  backend_function_name = "travel-guide-backend"
  # Created by hand (section 10), so its value never reaches Terraform state.
  database_url_parameter = "/travel-guide/database-url"

  # From the repository rather than aws_caller_identity, whose read prints the id in every
  # plan; sensitive() keeps it out of the two policies' plan output too.
  account_id = sensitive(aws_ecr_repository.backend.registry_id)
  partition  = data.aws_partition.current.partition
  # Built rather than read from the function, which would make a cycle with the ECR policy.
  backend_function_arn       = "arn:${local.partition}:lambda:${var.aws_region}:${local.account_id}:function:${local.backend_function_name}"
  database_url_parameter_arn = "arn:${local.partition}:ssm:${var.aws_region}:${local.account_id}:parameter${local.database_url_parameter}"

  # Never set here: AWS_REGION (Lambda sets it), the Dockerfile's variables (PATH, the model
  # cache, AWS_LWA_*), an API key, or ANTHROPIC_LOG (SDK debug logs could hold questions).
  backend_environment = merge(
    {
      ACCESS_CODE                  = var.access_code
      DATABASE_URL_PARAMETER       = local.database_url_parameter
      ANTHROPIC_FEDERATION_RULE_ID = var.anthropic_federation_rule_id
      ANTHROPIC_ORGANIZATION_ID    = var.anthropic_organization_id
      ANTHROPIC_SERVICE_ACCOUNT_ID = var.anthropic_service_account_id
      ANTHROPIC_WORKSPACE_ID       = var.anthropic_workspace_id
    },
    { # optional: left out when unset, so the app's default applies
      for name, value in {
        DAILY_QUESTION_CAP = var.daily_question_cap == null ? null : tostring(var.daily_question_cap)
        ANSWER_MODEL       = var.answer_model
      } : name => value if value != null
    },
  )
}

# Created before the function, so Lambda never makes its own that keeps logs forever. Logs hold
# errors, timings and the zone ID only, never questions (ADR 0009).
resource "aws_cloudwatch_log_group" "backend" {
  name              = "/aws/lambda/${local.backend_function_name}"
  retention_in_days = 14
}

# The identity the function runs as. A fixed name, because the Claude console's federation rule
# names this exact role ARN.
resource "aws_iam_role" "backend" {
  name = "travel-guide-backend-lambda"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

# Inline, so it lives and dies with the role. Nothing for ECR (the repository policy covers the
# image) and no kms:Decrypt (the AWS-managed aws/ssm key already lets the account decrypt).
resource "aws_iam_role_policy" "backend" {
  name = "travel-guide-backend"
  role = aws_iam_role.backend.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "WriteItsLogs"
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.backend.arn}:*"
      },
      {
        # The Claude sign-in token (ADR 0006): only for Anthropic, and at most 5 minutes long.
        # The action has no resource types, hence "*".
        Sid      = "ClaudeSignInToken"
        Effect   = "Allow"
        Action   = "sts:GetWebIdentityToken"
        Resource = "*"
        Condition = {
          "ForAllValues:StringEquals" = { "sts:IdentityTokenAudience" = "https://api.anthropic.com" }
          Null                        = { "sts:IdentityTokenAudience" = "false" }
          NumericLessThanEquals       = { "sts:DurationSeconds" = "300" }
        }
      },
      {
        Sid      = "ReadTheDatabaseUrl"
        Effect   = "Allow"
        Action   = "ssm:GetParameter"
        Resource = local.database_url_parameter_arn
      },
    ]
  })
}

resource "aws_lambda_function" "backend" {
  function_name = local.backend_function_name
  role          = aws_iam_role.backend.arn
  package_type  = "Image"
  # sensitive(): the repository URL starts with the account id.
  image_uri     = sensitive("${aws_ecr_repository.backend.repository_url}:${var.backend_image_tag}")
  architectures = ["x86_64"] # built natively on Windows; the same CPU as the ingest vectors
  memory_size   = 1024
  timeout       = 30 # the API Gateway integration's limit too

  environment {
    variables = local.backend_environment
  }

  lifecycle {
    ignore_changes = [image_uri] # scripts/deploy_backend.py deploys code
  }

  depends_on = [
    aws_cloudwatch_log_group.backend,
    aws_iam_role_policy.backend,
    aws_ecr_repository_policy.backend,
  ]
}
