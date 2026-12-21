# The HTTPS certificate for the site's own address (var.site_domain). ACM public certificates
# are free and renew themselves (they last 198 days). DNS validation: ACM gives a CNAME record
# to add at the DNS host (output certificate_validation_records) to prove the domain is yours;
# keep that record for as long as the site runs, because each renewal checks it again.

locals {
  # CloudFront only accepts certificates from us-east-1, whatever aws_region is.
  cert_region = "us-east-1"
}

resource "aws_acm_certificate" "site" {
  region            = local.cert_region
  domain_name       = var.site_domain
  validation_method = "DNS"

  # A replacement certificate is created before the old one is deleted, so one in use by
  # CloudFront is never left without a successor (recommended by the provider docs).
  lifecycle {
    create_before_destroy = true
  }
}

# Waits until ACM has issued the certificate (at once if it already has). The distribution
# reads the certificate through this, so Terraform never attaches one that isn't issued.
# Not a real AWS object: nothing is created or billed.
resource "aws_acm_certificate_validation" "site" {
  region          = local.cert_region
  certificate_arn = aws_acm_certificate.site.arn

  # No validation_record_fqdns: the CNAME lives at the DNS host, not in Terraform.
  # 10 minutes instead of 75: applied before the certificate is issued, this fails soon
  # (and creates nothing) rather than hanging.
  timeouts {
    create = "10m"
  }
}
