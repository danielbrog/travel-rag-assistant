# The backend's public address: an API Gateway HTTP API that hands every request to the Lambda
# (lambda.tf). One catch-all route; the app's /api/* paths are routed by FastAPI. CloudFront's
# /api/* will point here later; until then the address is the api_url output (sensitive), and
# the access code, this throttle and the daily cap guard it (ADR 0008). Checks and the stop:
# docs/deployment.md section 11.
resource "aws_apigatewayv2_api" "backend" {
  name          = "travel-guide-backend"
  protocol_type = "HTTP"
  # No CORS: the browser will reach it through the site's own CloudFront address (one origin).
}

# Passes the request through unchanged (payload format 2.0, what the Lambda Web Adapter reads)
# and waits up to 30 s, HTTP APIs' maximum and the function's timeout.
resource "aws_apigatewayv2_integration" "backend" {
  api_id           = aws_apigatewayv2_api.backend.id
  integration_type = "AWS_PROXY"
  # How API Gateway calls Lambda, whatever the visitor's method.
  integration_method = "POST"
  # sensitive(): the function's ARN holds the account id.
  integration_uri        = sensitive(aws_lambda_function.backend.invoke_arn)
  payload_format_version = "2.0"
  timeout_milliseconds   = 30000
}

resource "aws_apigatewayv2_route" "backend" {
  api_id    = aws_apigatewayv2_api.backend.id
  route_key = "$default" # every method and path
  target    = "integrations/${aws_apigatewayv2_integration.backend.id}"
}

# The $default stage serves at the address's root (no /prod prefix) and deploys each change.
# The throttle is for all visitors combined: a token bucket refilled at 1 request a second,
# holding at most 5, so a burst of 5 passes and the rest get 429 until it refills. It bounds
# how much Lambda and Neon work a flood can cause; whether throttled 429s are billed is
# unconfirmed (ADR 0008). No access logs: they would cost money and hold visitors' addresses.
resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.backend.id
  name        = "$default"
  auto_deploy = true

  default_route_settings {
    throttling_rate_limit  = 1
    throttling_burst_limit = 5
  }
}

# Lets this API, and only its $default route, invoke the function.
resource "aws_lambda_permission" "api" {
  statement_id  = "AllowTheHttpApi"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.backend.function_name
  principal     = "apigateway.amazonaws.com"
  # sensitive(): the execution ARN holds the account id (a replaced API would print it).
  source_arn = sensitive("${aws_apigatewayv2_api.backend.execution_arn}/*/$default")
}
