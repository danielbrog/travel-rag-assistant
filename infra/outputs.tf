# Read by the upload commands in docs/deployment.md: terraform output -raw <name>

output "site_bucket" {
  description = "Name of the S3 bucket that holds the Angular build."
  value       = aws_s3_bucket.site.bucket
}

output "distribution_id" {
  description = "CloudFront distribution id, for cache invalidations."
  value       = aws_cloudfront_distribution.site.id
}

output "site_url" {
  description = "The site's address until the custom domain arrives."
  value       = "https://${aws_cloudfront_distribution.site.domain_name}"
}
