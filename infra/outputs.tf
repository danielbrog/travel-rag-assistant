# Read by scripts/deploy_site.py and scripts/deploy_backend.py (docs/deployment.md sections 6
# and 9) and the guide's checks.

output "site_bucket" {
  description = "Name of the S3 bucket that holds the Angular build."
  value       = aws_s3_bucket.site.bucket
}

output "distribution_id" {
  description = "CloudFront distribution id, for cache invalidations."
  value       = aws_cloudfront_distribution.site.id
}

# The CNAME record(s) to add at the DNS host so ACM can issue the certificate (domain.tf).
# Trailing dots are removed: Squarespace can't save records that end in one.
output "certificate_validation_records" {
  description = "The CNAME record(s) to add at the DNS host to validate the certificate."
  value = [
    for record in aws_acm_certificate.site.domain_validation_options : {
      name  = trimsuffix(record.resource_record_name, ".")
      type  = record.resource_record_type
      value = trimsuffix(record.resource_record_value, ".")
    }
  ]
}

output "site_url" {
  description = "The site's address. Works once the CNAME at the DNS host exists; until then use distribution_domain_name."
  value       = "https://${var.site_domain}"
}

output "distribution_domain_name" {
  description = "CloudFront's own address for the site: the target of the site's CNAME at the DNS host."
  value       = aws_cloudfront_distribution.site.domain_name
}

output "ecr_repository_url" {
  description = "Where scripts/deploy_backend.py pushes the backend image."
  value       = aws_ecr_repository.backend.repository_url
  sensitive   = true # starts with the account id; terraform output -json still returns it
}

output "lambda_function_name" {
  description = "The backend Lambda; scripts/deploy_backend.py points it at each new image."
  value       = aws_lambda_function.backend.function_name
}

# Sensitive so it isn't printed after every apply: the backend's direct address, which
# scripts/deploy_backend.py checks (visitors use the site's /api/*). Read it with:
# terraform output -raw api_url
output "api_url" {
  description = "The HTTP API's address (no trailing slash); the app's routes are under /api."
  value       = aws_apigatewayv2_api.backend.api_endpoint
  sensitive   = true
}
