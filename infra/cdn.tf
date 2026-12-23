# CloudFront serves the site over HTTPS from edge locations, reading the private bucket.

# Origin Access Control: CloudFront signs its requests to the bucket, which the bucket policy
# in site.tf checks.
resource "aws_cloudfront_origin_access_control" "site" {
  name                              = "travel-guide-site"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

# AWS's managed policy for static files: honours each file's Cache-Control (set at upload,
# see docs/deployment.md) with a 1 s minimum, and compresses with gzip and brotli.
data "aws_cloudfront_cache_policy" "caching_optimized" {
  name = "Managed-CachingOptimized"
}

# AWS's managed policy for the API: every TTL is 0, so nothing is cached, no requests are
# collapsed into one, and error statuses aren't cached either (AWS: "If you're using the
# CachingDisabled managed cache policy, CloudFront won't cache these status codes").
data "aws_cloudfront_cache_policy" "caching_disabled" {
  name = "Managed-CachingDisabled"
}

# What CloudFront passes on to the API: only what the app reads. Not the managed
# AllViewerExceptHostHeader, which forwards every header, cookie and query string (so parent-
# domain cookies and a forged x-amzn-request-context would reach the Lambda). Host isn't listed,
# so CloudFront sends the API's own domain, which API Gateway needs. The body and Content-Length
# are always forwarded.
resource "aws_cloudfront_origin_request_policy" "api" {
  name    = "travel-guide-api"
  comment = "Brog's Travel Guide API: Content-Type and X-Access-Code only"

  headers_config {
    header_behavior = "whitelist"
    headers {
      items = ["Content-Type", "X-Access-Code"]
    }
  }

  cookies_config {
    cookie_behavior = "none"
  }

  # No route reads a query string today. A future query parameter must be added here, or
  # CloudFront silently drops it.
  query_strings_config {
    query_string_behavior = "none"
  }
}

# Security headers on every response. override = true makes this policy the source of truth.
resource "aws_cloudfront_response_headers_policy" "security" {
  name = "travel-guide-security-headers"

  security_headers_config {
    # Browsers use HTTPS only for this host for a year (no subdomains, no preload list).
    strict_transport_security {
      access_control_max_age_sec = 31536000
      override                   = true
    }

    # Files are used only as the type they're served with.
    content_type_options {
      override = true
    }

    # No other site may show this page in a frame.
    frame_options {
      frame_option = "DENY"
      override     = true
    }

    referrer_policy {
      referrer_policy = "strict-origin-when-cross-origin"
      override        = true
    }

    # Content-Security-Policy: where the page may load things from ('self' = this site only).
    # Scripts are strict; styles allow inline because Angular adds <style> tags while it runs
    # (ADR 0018). Keep in step with scripts/check_build_csp.py, which checks the build against it.
    content_security_policy {
      content_security_policy = join("; ", [
        "default-src 'self'",               # anything not named below (images, fonts, /api calls)
        "script-src 'self'",                # our own .js files only: no inline scripts or onclick=
        "style-src 'self' 'unsafe-inline'", # our CSS files plus Angular's runtime <style> tags
        "object-src 'none'",                # no plugins
        "base-uri 'self'",                  # a <base> tag can't point links elsewhere
        "form-action 'self'",               # forms submit to this site only
        "frame-ancestors 'none'",           # no site may frame this page (like X-Frame-Options)
      ])
      override = true
    }
  }
}

resource "aws_cloudfront_distribution" "site" {
  enabled             = true
  comment             = "Brog's Travel Guide"
  default_root_object = "index.html"
  is_ipv6_enabled     = true
  http_version        = "http2and3"
  price_class         = "PriceClass_100" # US, Canada, Mexico and Europe edges: the cheapest

  # The site's own address (domain.tf). The *.cloudfront.net address keeps working too.
  aliases = [var.site_domain]

  # Regional bucket domain: the global one can redirect for buckets outside us-east-1.
  origin {
    origin_id                = "site"
    domain_name              = aws_s3_bucket.site.bucket_regional_domain_name
    origin_access_control_id = aws_cloudfront_origin_access_control.site.id
  }

  # The backend's HTTP API (api.tf). Its $default stage serves at the root, so no origin_path:
  # /api/answer here is /api/answer there. Referenced, so a recreated API is re-pointed by the
  # next apply.
  origin {
    origin_id   = "api"
    domain_name = replace(aws_apigatewayv2_api.backend.api_endpoint, "https://", "")

    custom_origin_config {
      http_port              = 80 # required, unused: https-only below
      https_port             = 443
      origin_protocol_policy = "https-only"
      origin_ssl_protocols   = ["TLSv1.2"]
      # Above API Gateway's 30 s so the gateway's own error answers first, not a CloudFront
      # 504 page. The other time limits: backend/src/travel_guide/limits.py.
      origin_read_timeout = 35
    }
  }

  # /api/* goes to the backend, path unchanged and uncached. No custom_error_response (here or
  # for the site), so the API's own 401/403/404/429 reach the page unchanged.
  ordered_cache_behavior {
    path_pattern     = "/api/*"
    target_origin_id = "api"
    # CloudFront offers three fixed sets; this is the one with POST. FastAPI answers 405 to the
    # methods it doesn't route.
    allowed_methods = ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]
    cached_methods  = ["GET", "HEAD"] # required; CachingDisabled caches nothing
    # Not redirect-to-https: a redirected POST loses its body after sending the code in clear.
    viewer_protocol_policy     = "https-only"
    cache_policy_id            = data.aws_cloudfront_cache_policy.caching_disabled.id
    origin_request_policy_id   = aws_cloudfront_origin_request_policy.api.id
    response_headers_policy_id = aws_cloudfront_response_headers_policy.security.id
  }

  default_cache_behavior {
    target_origin_id           = "site"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    cache_policy_id            = data.aws_cloudfront_cache_policy.caching_optimized.id
    response_headers_policy_id = aws_cloudfront_response_headers_policy.security.id
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  # The ACM certificate for the site's address, through the validation resource so Terraform
  # waits until it is issued.
  viewer_certificate {
    acm_certificate_arn      = aws_acm_certificate_validation.site.certificate_arn
    ssl_support_method       = "sni-only"     # free; dedicated IPs ("vip") cost about $600/month
    minimum_protocol_version = "TLSv1.2_2021" # TLS 1.2 or newer, modern ciphers only
  }
}
