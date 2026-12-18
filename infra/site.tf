# The private bucket that holds the Angular build. Only the CloudFront distribution in cdn.tf
# can read it; nothing in it is public.
resource "aws_s3_bucket" "site" {
  # Bucket names are global: AWS adds a random suffix, so no personal name is committed.
  # Changing the prefix replaces the bucket (and, with force_destroy, empties the site).
  bucket_prefix = "travel-guide-site-"

  # The contents are rebuilt from git, so Terraform may delete a bucket that still has files.
  force_destroy = true
}

# New buckets already block public access; stating it keeps the bucket private even if the
# account default changes.
resource "aws_s3_bucket_public_access_block" "site" {
  bucket = aws_s3_bucket.site.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# Read-only access for this one distribution and nothing else. No s3:ListBucket, so a missing
# file returns 403 rather than revealing which files exist.
data "aws_iam_policy_document" "site_read" {
  statement {
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.site.arn}/*"]

    principals {
      type        = "Service"
      identifiers = ["cloudfront.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "AWS:SourceArn"
      values   = [aws_cloudfront_distribution.site.arn]
    }
  }
}

resource "aws_s3_bucket_policy" "site" {
  bucket = aws_s3_bucket.site.id
  policy = data.aws_iam_policy_document.site_read.json

  # S3 can reject two settings changes to one bucket at the same time.
  depends_on = [aws_s3_bucket_public_access_block.site]
}
